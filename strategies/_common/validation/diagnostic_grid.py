"""規則集 1.3 diagnostic_grid 的機制檢查：網格檔驗證、dg.* 條件、網格採用時的 N 追加。

規則集 1.3 的宣稱是：事前登記的參數網格，每個格點記 diagnostic、ΔN=0；日後 selection
採用網格內任一非選用點，N 追加整個網格的格點數 |G|。這個宣稱只有在下面這些事被**機制**
擋住時才成立，所以本模組每一項檢查都對應一種「不擋就能悄悄作弊」的做法：

==========================  =================================================
條件                         這裡怎麼檢查
==========================  =================================================
dg.prereg_before_run         diagnostic 記錄的 grid_sha256 必須等於網格檔現值；
                             started_at 不得早於網格檔的 registered_at。網格檔首次
                             commit 時間的比對需要 git，在 scripts/check_diagnostic_grids.py。
dg.frozen_selected_point     網格檔的 selected_point 必須在網格內、且每一維都是內點。
dg.complete_grid             每個網格回報「完整／不完整／有錯誤格點」；不完整不是違規，
                             但參數高原的結論只能寫「不完整」。
dg.no_peek_adjust            網格檔由 append-only hook 凍結（scripts/check_append_only.py）；
                             diagnostic 記錄的格點不在網格內即違規。
dg.window                    diagnostic 記錄的 window 只准 exploration／full。
adoption_rule                selection 記錄的參數若在任一維落在網格值上、且不等於選用點，
                             ledger 必須有一筆 grid_charge（delta_n = |G|）；參數讀不到就
                             fail-closed，不猜「大概沒採用」。
violation                    上述任一條件不成立的網格，同樣必須有 grid_charge。
==========================  =================================================

一個網格最多只需要計費一次：|G| 代表「看過的 k 個選項」，同一個網格再被採用不會讓人
多看到任何選項。

判斷值（g_cap 49、每維至少 3 值、至多 3 維）與規則集 1.3 相同；
tests/test_diagnostic_grid.py 會在 1.3 檔案存在時比對兩邊一致。

本模組是純函式：不寫檔、不呼叫 git。只依賴 stdlib 與 PyYAML，與 validation 子套件的
「可整份搬進 gs_common」不變式一致。
"""
from __future__ import annotations

import hashlib
import itertools
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

SCHEMA = "diagnostic-grid/1"
GRID_GLOB = "strategies/*/diagnostic_grid*.yaml"

# 與 stat-ruleset 1.3 diagnostic_grid.parameters 相同（判斷值，調整須升版規則集）。
G_CAP = 49
MIN_VALUES_PER_AXIS = 3
MAX_AXES = 3
ALLOWED_WINDOWS = ("exploration", "full")
CHARGE_REASONS = ("adoption", "violation")


@dataclass(frozen=True)
class Grid:
    grid_id: str
    strategy: str
    axes: dict[str, list[Any]]
    selected_point: dict[str, Any]
    registered_at: str
    window: str
    path: str
    sha256: str

    @property
    def size(self) -> int:
        n = 1
        for values in self.axes.values():
            n *= len(values)
        return n

    def points(self) -> list[dict[str, Any]]:
        names = list(self.axes)
        return [dict(zip(names, combo)) for combo in itertools.product(*self.axes.values())]

    def contains(self, point: Mapping[str, Any]) -> bool:
        return set(point) == set(self.axes) and all(
            _eq_any(point[k], self.axes[k]) for k in self.axes)


# --------------------------------------------------------------------------
# 網格檔
# --------------------------------------------------------------------------

def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _eq(a: Any, b: Any) -> bool:
    """數值以數值比較（252 == 252.0），其餘原樣比較。bool 不當數值。"""
    num = (int, float)
    if isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool) and not isinstance(b, bool):
        return float(a) == float(b)
    return a == b


def _canon(v: Any) -> Any:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return v


def _point_key(point: Mapping[str, Any]) -> tuple:
    return tuple(sorted((k, repr(_canon(v))) for k, v in point.items()))


def _eq_any(v: Any, values: Iterable[Any]) -> bool:
    return any(_eq(v, x) for x in values)


def validate_grid_spec(spec: Any, where: str = "?") -> list[str]:
    """網格檔本身的格式與 dg.frozen_selected_point。回傳問題清單，空 list 代表合格。"""
    if not isinstance(spec, Mapping):
        return [f"{where}：網格檔不是 mapping。"]
    p: list[str] = []
    if spec.get("schema") != SCHEMA:
        p.append(f"{where}：schema 應為 {SCHEMA}。")
    for key in ("grid_id", "strategy", "registered_at"):
        if not spec.get(key):
            p.append(f"{where}：缺 {key}。")
    if spec.get("registered_at") and _parse_ts(spec["registered_at"]) is None:
        p.append(f"{where}：registered_at 不是 ISO 時間。")
    if spec.get("window") not in ALLOWED_WINDOWS:
        p.append(f"{where}：window 必須是 {'／'.join(ALLOWED_WINDOWS)}（dg.window，診斷不得讀封存窗）。")
    axes = spec.get("axes")
    if not isinstance(axes, Mapping) or not axes:
        return p + [f"{where}：缺 axes。"]
    if len(axes) > MAX_AXES:
        p.append(f"{where}：網格有 {len(axes)} 維，上限 {MAX_AXES}。")
    size = 1
    for name, values in axes.items():
        if not isinstance(values, list) or len(values) < MIN_VALUES_PER_AXIS:
            p.append(f"{where}：{name} 至少要 {MIN_VALUES_PER_AXIS} 個值（選用點須為內點）。")
            continue
        if any(_eq(a, b) for a, b in itertools.combinations(values, 2)):
            p.append(f"{where}：{name} 有重複值。")
        size *= len(values)
    if size > G_CAP:
        p.append(f"{where}：網格 {size} 點，超過上限 {G_CAP}。")
    sel = spec.get("selected_point")
    if not isinstance(sel, Mapping) or set(sel) != set(axes):
        return p + [f"{where}：selected_point 的維度必須與 axes 完全相同（dg.frozen_selected_point）。"]
    for name, values in axes.items():
        if not isinstance(values, list) or len(values) < MIN_VALUES_PER_AXIS:
            continue
        idx = [i for i, v in enumerate(values) if _eq(v, sel[name])]
        if not idx:
            p.append(f"{where}：選用點的 {name}={sel[name]!r} 不在網格值內。")
        elif idx[0] in (0, len(values) - 1):
            p.append(f"{where}：選用點的 {name}={sel[name]!r} 在網格邊緣，必須是內點（dg.frozen_selected_point）。")
    return p


def load_grids(repo_root: Path) -> tuple[dict[str, Grid], list[str]]:
    """讀 repo 內所有網格檔。回傳 (grid_id -> Grid, 問題清單)。格式不合格的網格不載入。"""
    root = Path(repo_root)
    grids: dict[str, Grid] = {}
    problems: list[str] = []
    for path in sorted(root.glob(GRID_GLOB)):
        rel = path.relative_to(root).as_posix()
        try:
            spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            problems.append(f"{rel}：YAML 解析失敗——{e}")
            continue
        issues = validate_grid_spec(spec, rel)
        if issues:
            problems.extend(issues)
            continue
        if spec["strategy"] != path.parent.name:
            problems.append(f"{rel}：strategy={spec['strategy']!r} 與所在目錄 {path.parent.name!r} 不符。")
            continue
        gid = str(spec["grid_id"])
        if gid in grids:
            problems.append(f"{rel}：grid_id {gid!r} 與 {grids[gid].path} 重複。")
            continue
        grids[gid] = Grid(
            grid_id=gid, strategy=str(spec["strategy"]),
            axes={k: list(v) for k, v in spec["axes"].items()},
            selected_point=dict(spec["selected_point"]),
            registered_at=str(spec["registered_at"]), window=str(spec["window"]),
            path=rel, sha256=file_sha256(path),
        )
    return grids, problems


# --------------------------------------------------------------------------
# ledger 記錄
# --------------------------------------------------------------------------

def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else None


def _block(rec: Mapping[str, Any]) -> Mapping[str, Any]:
    b = rec.get("stat_decision")
    return b if isinstance(b, Mapping) else {}


def record_strategy(rec: Mapping[str, Any]) -> str | None:
    if rec.get("strategy"):
        return str(rec["strategy"])
    graph = (((rec.get("graph_ref") or {}).get("snapshot") or {}).get("graph") or {})
    return graph.get("strategy")


def record_params(rec: Mapping[str, Any]) -> dict[str, Any] | None:
    """selection 記錄的參數，鍵名與網格 axes 同一套命名。

    - 記錄頂層有 ``params``（扁平 mapping）時直接使用；
    - graph 執行的記錄取 ``graph_ref.snapshot.graph.nodes``，鍵名為 ``<node_id>.<param>``。
    讀不到就回 None——呼叫端必須把 None 當成「無法判定」，不得當成「沒採用」。
    """
    if isinstance(rec.get("params"), Mapping):
        return dict(rec["params"])
    graph = (((rec.get("graph_ref") or {}).get("snapshot") or {}).get("graph") or {})
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return None
    out: dict[str, Any] = {}
    for node in nodes:
        for k, v in (node.get("params") or {}).items():
            out[f"{node.get('id')}.{k}"] = v
    return out


def is_grid_run(rec: Mapping[str, Any]) -> bool:
    return isinstance(_block(rec).get("diagnostic_grid"), Mapping)


def is_grid_charge(rec: Mapping[str, Any]) -> bool:
    return _block(rec).get("grid_charge") is True


def audit_grid_charge_shape(rec: Mapping[str, Any]) -> list[str]:
    """grid_charge 記錄的結構檢查（不需要網格檔；|G| 是否正確在 audit_grid_ledger）。"""
    b = _block(rec)
    tid = rec.get("trial_id", "?")
    p: list[str] = []
    if b.get("purpose") != "selection":
        p.append(f"{tid}：grid_charge 必須是 selection——它的用途就是把網格計入 N。")
    d = b.get("delta_n")
    if not isinstance(d, int) or isinstance(d, bool) or d < 1:
        p.append(f"{tid}：grid_charge 的 delta_n 必須是正整數 |G|（記載為 {d!r}）。")
    if b.get("may_be_selected") is not False:
        p.append(f"{tid}：grid_charge 必須標 may_be_selected=false。")
    if not b.get("grid_id"):
        p.append(f"{tid}：grid_charge 缺 grid_id。")
    if b.get("reason") not in CHARGE_REASONS:
        p.append(f"{tid}：grid_charge 的 reason 必須是 {'／'.join(CHARGE_REASONS)}。")
    if not b.get("triggered_by"):
        p.append(f"{tid}：grid_charge 缺 triggered_by（觸發計費的 trial_id 或違規說明）。")
    for k in ("decision_path", "rule_id", "threshold", "primary_test"):
        if b.get(k) is not None:
            p.append(f"{tid}：grid_charge 不得夾帶檢定處方欄位 {k}。")
    return p


def _latest(records: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    from .decision import latest_by_trial_id
    return list(latest_by_trial_id(records))


def audit_grid_ledger(records: Sequence[Mapping[str, Any]], grids: Mapping[str, Grid]) -> dict:
    """dg.* 與 adoption_rule 的稽核。回傳 {problems, grids}；grids 為每個網格的狀態摘要。"""
    problems: list[str] = []
    latest = _latest(records)
    violated: dict[str, list[str]] = {gid: [] for gid in grids}
    runs: dict[str, list[Mapping[str, Any]]] = {gid: [] for gid in grids}

    # --- diagnostic 網格格點 -------------------------------------------------
    for rec in latest:
        if not is_grid_run(rec):
            continue
        b = _block(rec)
        tid = rec.get("trial_id", "?")
        ref = b["diagnostic_grid"]
        gid = ref.get("grid_id")
        grid = grids.get(gid)
        if grid is None:
            problems.append(f"{tid}：diagnostic_grid 指向不存在（或格式不合格）的網格 {gid!r}。")
            continue
        runs[gid].append(rec)
        if b.get("purpose") != "diagnostic" or b.get("delta_n") != 0:
            violated[gid].append(f"{tid}：網格格點必須記 purpose=diagnostic、delta_n=0。")
        if ref.get("grid_sha256") != grid.sha256:
            violated[gid].append(f"{tid}：grid_sha256 與網格檔現值不符——網格在執行後被改過，或記錄抄錯（dg.prereg_before_run／dg.no_peek_adjust）。")
        point = ref.get("point")
        if not isinstance(point, Mapping) or not grid.contains(point):
            violated[gid].append(f"{tid}：格點 {point!r} 不在登記的網格內（dg.no_peek_adjust）。")
        if b.get("window") not in ALLOWED_WINDOWS:
            violated[gid].append(f"{tid}：window={b.get('window')!r}；網格只准讀 {'／'.join(ALLOWED_WINDOWS)}（dg.window）。")
        started, reg = _parse_ts(rec.get("started_at")), _parse_ts(grid.registered_at)
        if started is None:
            violated[gid].append(f"{tid}：缺可解析的 started_at，無法確認在登記之後才執行（dg.prereg_before_run）。")
        elif reg is not None and started < reg:
            violated[gid].append(f"{tid}：started_at 早於網格登記時間 {grid.registered_at}（dg.prereg_before_run）。")

    # --- 計費記錄 -----------------------------------------------------------
    charged: dict[str, list[Mapping[str, Any]]] = {}
    for rec in latest:
        if not is_grid_charge(rec):
            continue
        b = _block(rec)
        gid = b.get("grid_id")
        grid = grids.get(gid)
        tid = rec.get("trial_id", "?")
        if grid is None:
            problems.append(f"{tid}：grid_charge 指向不存在的網格 {gid!r}。")
            continue
        if b.get("delta_n") != grid.size:
            problems.append(f"{tid}：grid_charge 的 delta_n={b.get('delta_n')!r}，應等於網格格點數 {grid.size}。")
        charged.setdefault(gid, []).append(rec)

    # --- adoption_rule ------------------------------------------------------
    adopted_by: dict[str, list[str]] = {gid: [] for gid in grids}
    for rec in latest:
        b = _block(rec)
        if (b.get("purpose") != "selection" or is_grid_charge(rec) or b.get("backfill") is True
                or not isinstance(b.get("delta_n"), int) or b.get("delta_n", 0) < 1):
            continue
        strat = record_strategy(rec)
        started = _parse_ts(rec.get("started_at"))
        for gid, grid in grids.items():
            if grid.strategy != strat or not runs[gid]:
                continue
            first_seen = min((t for t in (_parse_ts(r.get("started_at")) for r in runs[gid]) if t),
                             default=None)
            if first_seen is not None and started is not None and started < first_seen:
                continue            # 在看到網格任何結果之前的 selection，與網格無關
            tid = rec.get("trial_id", "?")
            params = record_params(rec)
            if params is None or not set(grid.axes) <= set(params):
                problems.append(
                    f"{tid}：{strat} 有已執行的網格 {gid}，但這筆 selection 讀不到 {sorted(grid.axes)} 的參數值，"
                    "無法判定是否採用網格值——補上參數，或直接追加 grid_charge（adoption_rule，fail-closed）。")
                continue
            if any(_eq_any(params[a], grid.axes[a]) and not _eq(params[a], grid.selected_point[a])
                   for a in grid.axes):
                adopted_by[gid].append(str(tid))

    # --- 結論：需要計費卻沒計費 -----------------------------------------------
    summary: dict[str, dict] = {}
    for gid, grid in grids.items():
        problems.extend(violated[gid])
        need = []
        if violated[gid]:
            need.append("violation")
        if adopted_by[gid]:
            need.append("adoption")
        if need and gid not in charged:
            why = "、".join({"violation": "dg 條件不成立", "adoption": f"被 {adopted_by[gid]} 採用網格值"}[k] for k in need)
            problems.append(f"{gid}：{why}，ledger 必須追加 grid_charge（delta_n={grid.size}）。")
        seen = {_point_key(_block(r)['diagnostic_grid']['point'])
                for r in runs[gid] if isinstance(_block(r)['diagnostic_grid'].get('point'), Mapping)}
        errors = sum(1 for r in runs[gid] if _block(r)["diagnostic_grid"].get("status") == "error")
        expected = {_point_key(pt) for pt in grid.points()}
        missing = len(expected - seen)
        state = ("未執行" if not runs[gid] else
                 "有錯誤格點" if errors else
                 "不完整" if missing else "完整")
        summary[gid] = {
            "strategy": grid.strategy, "size": grid.size, "path": grid.path,
            "points_run": len(seen & expected), "missing": missing, "errors": errors,
            "state": state, "violations": len(violated[gid]),
            "adopted_by": adopted_by[gid], "charged": gid in charged,
        }
    return {"problems": problems, "grids": summary}


__all__ = [
    "Grid", "SCHEMA", "GRID_GLOB", "G_CAP", "MIN_VALUES_PER_AXIS", "MAX_AXES",
    "validate_grid_spec", "load_grids", "file_sha256", "record_params", "record_strategy",
    "audit_grid_charge_shape", "audit_grid_ledger",
]
