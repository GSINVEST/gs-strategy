"""診斷網格的逐點執行：回測每個格點、把格點記錄寫進 ledger、把報酬寫進結果庫。

規則集 1.3 的 diagnostic_grid 只有在格點**確實照登記的網格、在登記之後**執行時才 ΔN=0。
所以這裡在動手之前先做前置檢查，任何一項不過就拒絕執行（不是警告）：

1. 規則集 1.3 已安裝（``rulesets/stat-ruleset-1.3.yaml`` 且 status=installed）。
   未安裝時 adoption_rule 不在效力內，跑網格只會產生沒有約束的「免費試驗」。
2. 網格檔格式合格（diagnostic_grid.validate_grid_spec）。
3. 網格檔已 commit，且工作樹裡的內容與 HEAD 相同（dg.prereg_before_run／dg.no_peek_adjust）。
4. 現有 ledger 對這個網格沒有任何 dg 違規。

執行規則：
- 每跑完一點就**立即**追加一筆 ledger 記錄並寫入結果庫——中途失敗不會遺失已完成的點，
  也不會留下「跑了卻沒記」的格點。
- 已有 status=ok 記錄的格點自動略過（冪等）；status=error 的格點只有 ``retry_errors`` 才重跑，
  重跑以同一個 trial_id 追加新行（ledger 取同 id 最後一筆）。
- 回測失敗記為 status=error，不得當作虧損、也不得略過不記（dg.complete_grid）。
- 回測函式可注入，預設用 dry run 的 zipline 模擬器（L1 成本、base 情境，與晉升閘門的
  perf 輸入同口徑）。

本模組不判斷任何結果的好壞，也不提供「挑最好的格點」——那會觸發 adoption_rule。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import pandas as pd
import yaml

from strategies._common.validation import diagnostic_grid as dg

RULESET_VERSION = "1.3"
BacktestFn = Callable[[Path, Mapping[str, Any], str, str], pd.Series]


class GridRunRefused(RuntimeError):
    """前置檢查不過：拒絕執行任何格點。"""


@dataclass
class GridPlan:
    grid: dg.Grid
    start: str
    end: str
    done: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)


def point_hash(point: Mapping[str, Any]) -> str:
    canon = json.dumps({k: dg._canon(v) for k, v in sorted(point.items())}, sort_keys=True)
    return hashlib.sha256(canon.encode()).hexdigest()[:12]


def trial_id(grid_id: str, point: Mapping[str, Any]) -> str:
    return f"t-dg-{grid_id}-{point_hash(point)}"


def backtest_key(grid_id: str, point: Mapping[str, Any]) -> str:
    return f"dg:{grid_id}:{point_hash(point)}"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)


def _read_ledger(ledger: Path) -> list[dict]:
    if not ledger.is_file():
        return []
    return [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x.strip()]


def ruleset_installed(repo: Path) -> bool:
    path = repo / "strategies/_common/validation/rulesets/stat-ruleset-1.3.yaml"
    if not path.is_file():
        return False
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return doc.get("version") == RULESET_VERSION and doc.get("status") == "installed"


def preflight(repo: Path, grid_id: str, ledger: Path, *, require_ruleset: bool = True) -> dg.Grid:
    """前置檢查；不過就丟 GridRunRefused。``require_ruleset=False`` 只給 dry-run 用。"""
    repo = Path(repo)
    if require_ruleset and not ruleset_installed(repo):
        raise GridRunRefused(
            "規則集 1.3 尚未安裝（rulesets/stat-ruleset-1.3.yaml，status=installed）。"
            "未安裝時 adoption_rule 不在效力內，不得執行網格。")
    grids, problems = dg.load_grids(repo)
    if grid_id not in grids:
        detail = "；".join(problems) if problems else "找不到"
        raise GridRunRefused(f"網格 {grid_id!r} 不可用：{detail}")
    grid = grids[grid_id]
    if not _git(repo, "log", "-1", "--format=%H", "--", grid.path).stdout.strip():
        raise GridRunRefused(f"{grid.path} 尚未 commit——網格必須先登記才能執行（dg.prereg_before_run）。")
    if _git(repo, "diff", "--quiet", "HEAD", "--", grid.path).returncode != 0:
        raise GridRunRefused(f"{grid.path} 與 HEAD 不同——網格登記後不得修改（dg.no_peek_adjust）。")
    reg = dg._parse_ts(grid.registered_at)
    if reg is None or reg > datetime.now(timezone.utc):
        raise GridRunRefused(f"{grid.path} 的 registered_at 不合理：{grid.registered_at}")
    audit = dg.audit_grid_ledger(_read_ledger(ledger), grids)
    mine = [p for p in audit["problems"] if grid_id in p or grid.path in p]
    if mine:
        raise GridRunRefused("ledger 對此網格已有違規，先處理（追加 grid_charge）再執行：" + "；".join(mine))
    return grid


def plan(repo: Path, grid_id: str, ledger: Path, *, end: str | None = None,
         require_ruleset: bool = True) -> GridPlan:
    repo = Path(repo)
    grid = preflight(repo, grid_id, ledger, require_ruleset=require_ruleset)
    if grid.window != "full":
        raise GridRunRefused(f"window={grid.window!r} 尚未支援；目前只支援 full（config 的 start～end）。")
    cfg = yaml.safe_load((repo / "strategies" / grid.strategy / "config.yaml").read_text(encoding="utf-8"))
    start, stop = str(cfg["start"]), str(end or cfg["end"])
    from strategies._common.validation.decision import latest_by_trial_id
    latest = {r.get("trial_id"): r for r in latest_by_trial_id(_read_ledger(ledger))}
    p = GridPlan(grid=grid, start=start, end=stop)
    for point in grid.points():
        rec = latest.get(trial_id(grid.grid_id, point))
        status = (((rec or {}).get("stat_decision") or {}).get("diagnostic_grid") or {}).get("status")
        (p.done if status == "ok" else p.errors if status == "error" else p.pending).append(point)
    return p


def _record(grid: dg.Grid, point: Mapping[str, Any], *, started: str, finished: str,
            status: str, error: str | None, metrics: Mapping[str, Any] | None) -> dict:
    ref = {"grid_id": grid.grid_id, "grid_sha256": grid.sha256, "point": dict(point), "status": status}
    if error:
        ref["error"] = error[:500]
    return {
        "schema": "research-trial/v1",
        "trial_id": trial_id(grid.grid_id, point),
        "parent_trial_id": None,
        "repo": "gs-strategy",
        "level": "trial",
        "purpose": "diagnostic",
        "strategy": grid.strategy,
        "hypothesis": f"診斷網格 {grid.grid_id} 格點 {json.dumps(dict(point), ensure_ascii=False)}",
        "config_ref": f"{grid.path}@{grid.sha256[:12]}",
        "backtest_key": backtest_key(grid.grid_id, point),
        "state": "complete" if status == "ok" else "failed",
        "started_at": started,
        "finished_at": finished,
        "disposition": "diagnostic",
        "metrics": dict(metrics or {}),
        "stat_decision": {
            "ruleset_version": RULESET_VERSION,
            "purpose": "diagnostic",
            "delta_n": 0,
            "may_be_selected": False,
            "no_statistical_claim": True,
            "basis": f"diagnostic_grid {grid.grid_id}：參數反應面，結果不得據以選用參數（規則集 1.3 adoption_rule）",
            "window": grid.window,
            "diagnostic_grid": ref,
        },
    }


def _metrics(returns: pd.Series) -> dict:
    from strategies._common.validation.report import max_drawdown
    from strategies._common.validation.sharpe import annualized_sharpe
    r = pd.Series(returns, dtype=float).replace([np.inf, -np.inf], np.nan).dropna()
    if len(r) < 2:
        return {"n_days": int(len(r))}
    return {"n_days": int(len(r)), "total_return": float((1 + r).prod() - 1),
            "sharpe": float(annualized_sharpe(r.to_numpy())), "max_drawdown": float(max_drawdown(r))}


def _store_results(results_db: Path, rec: dict, returns: pd.Series | None) -> None:
    from contextlib import closing

    from strategies._common import results
    m = rec.get("metrics") or {}
    row = {
        "run_id": rec["trial_id"], "recorded_at": rec["finished_at"], "strategy": rec["strategy"],
        "status": "complete" if rec["state"] == "complete" else "error",
        "message": rec["stat_decision"]["diagnostic_grid"].get("error"),
        "backtest_key": rec["backtest_key"], "new_trial": 0, "selection_n": None,
        "engine": "diagnostic_grid/zipline-L1-base", "model": None,
        "sharpe": m.get("sharpe"), "psr": None, "dsr": None, "max_drawdown": m.get("max_drawdown"),
        "cagr": None, "n_days": m.get("n_days"),
        "states": json.dumps({"diagnostic_grid": rec["stat_decision"]["diagnostic_grid"]["status"]}),
        "params": json.dumps(rec["stat_decision"]["diagnostic_grid"]["point"], ensure_ascii=False),
    }
    with closing(results.connect(results_db)) as conn, conn:
        conn.execute(f'INSERT OR REPLACE INTO runs ({",".join(row)}) VALUES ({",".join("?" * len(row))})',
                     list(row.values()))
        if returns is not None:
            conn.executemany("INSERT OR REPLACE INTO returns VALUES (?,?,?)",
                             [(rec["backtest_key"], pd.Timestamp(d).date().isoformat(), results._num(v))
                              for d, v in returns.items()])


def run(p: GridPlan, *, repo: Path, ledger: Path, results_db: Path, backtest: BacktestFn,
        retry_errors: bool = False, now: Callable[[], datetime] | None = None,
        log: Callable[[str], None] = print) -> dict:
    """依計畫逐點執行。回傳 {ran, ok, error, skipped}。"""
    clock = now or (lambda: datetime.now(timezone.utc))
    todo = p.pending + (p.errors if retry_errors else [])
    sdir = Path(repo) / "strategies" / p.grid.strategy
    counts = {"ran": 0, "ok": 0, "error": 0, "skipped": len(p.done) + (0 if retry_errors else len(p.errors))}
    ledger.parent.mkdir(parents=True, exist_ok=True)
    for i, point in enumerate(todo, start=1):
        started = clock().isoformat()
        returns, error = None, None
        try:
            returns = backtest(sdir, dict(point), p.start, p.end)
            if not isinstance(returns, pd.Series) or returns.empty:
                raise ValueError("回測沒有產生任何報酬")
        except Exception as e:                       # noqa: BLE001 —— 失敗要記帳，不能讓整批中斷
            returns, error = None, f"{type(e).__name__}: {e}"
        status = "ok" if error is None else "error"
        rec = _record(p.grid, point, started=started, finished=clock().isoformat(), status=status,
                      error=error, metrics=_metrics(returns) if returns is not None else None)
        with ledger.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        _store_results(results_db, rec, returns)
        counts["ran"] += 1
        counts[status] += 1
        log(f"[{i}/{len(todo)}] {p.grid.grid_id} {json.dumps(dict(point), ensure_ascii=False)} -> {status}"
            + (f"（{error}）" if error else ""))
    return counts


def grid_return_matrix(results_db: Path, grid: dg.Grid) -> pd.DataFrame:
    """結果庫中此網格所有 status=ok 格點的日報酬，列＝共同日期、欄＝格點（PBO 的 T×|G| 輸入）。

    只取所有格點都有值的日期；格點不齊時欄數會少於 |G|，呼叫端應先確認網格「完整」。
    """
    from contextlib import closing

    from strategies._common import results
    cols: dict[str, pd.Series] = {}
    with closing(results.connect(results_db)) as conn:
        for point in grid.points():
            key = backtest_key(grid.grid_id, point)
            ok = conn.execute("SELECT 1 FROM runs WHERE backtest_key=? AND status='complete'", (key,)).fetchone()
            if not ok:
                continue
            rows = conn.execute("SELECT date, ret FROM returns WHERE backtest_key=? ORDER BY date", (key,)).fetchall()
            cols[json.dumps(dict(point), ensure_ascii=False, sort_keys=True)] = pd.Series(
                {r["date"]: r["ret"] for r in rows}, dtype=float)
    return pd.DataFrame(cols).dropna(how="any")


def zipline_backtest(capital_base: float | None = None) -> BacktestFn:
    """預設回測：dry run 的 zipline 模擬器，L1 成本 base 情境（與晉升閘門 perf 輸入同口徑）。

    需要 zipline-tej、TEJAPI_KEY 與 tquant_future bundle；在沒有這些的環境，呼叫時才會失敗。
    """
    def _bt(strategy_dir: Path, overrides: Mapping[str, Any], start: str, end: str) -> pd.Series:
        from strategies._common.dryrun.costs import scenario_params
        from strategies._common.dryrun.zl_adapter import ZiplineSimRunner
        cfg = yaml.safe_load((Path(strategy_dir) / "config.yaml").read_text(encoding="utf-8"))
        runner = ZiplineSimRunner()
        stop = min(end, runner.latest_snapshot())
        base_spread = float(cfg.get("params", {}).get("spread_points", 6.0))
        sim = runner.simulate(Path(strategy_dir), start=start, end=stop,
                              capital_base=float(capital_base or cfg.get("capital_base", 5_000_000)),
                              params=scenario_params("base", base_spread), scenario="base",
                              param_overrides=dict(overrides))
        eq = pd.Series({d.session: d.equity for d in sim.daily}).sort_index()
        return eq.pct_change().dropna()
    return _bt


__all__ = ["GridRunRefused", "GridPlan", "preflight", "plan", "run", "grid_return_matrix",
           "zipline_backtest", "trial_id", "backtest_key", "point_hash", "ruleset_installed"]
