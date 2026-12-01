"""selection 記錄的參數快照：把一次執行實際用到的策略參數，正規化成 ``params.<name>`` 鍵名。

規則集 1.3 的 adoption_rule 要判斷「這次 selection 有沒有採用診斷網格裡的非選用點」，
網格的 axes 用的是 config.yaml 的鍵名（``params.lookback``）。不同執行路徑的參數長相不同：

- 策略池 coarse graph（``data.pool_strategy`` → ``backtest.pool_zipline``）：StrategyBundle 的
  ``meta.params`` 就是 config.yaml 的 ``params`` 區段實際值，直接加前綴。
- 組合式 graph（例 tsmom_tx_mtx/graph.json）：參數散在各節點（``momentum.lookback``）。
  節點參數名若與 config.yaml 的 params 同名，且全 graph 只有一個值，就映射成 ``params.<name>``；
  同名卻有兩個不同值時**不映射**（無法判定是哪一個），讓稽核 fail-closed，而不是猜。
  graph 沒設的參數**不從 config 補**：graph 沒設就用 graph 自己的預設，不是 config 的值。

只收純量（int／float／bool／str）；dict／list（例 per_contract_cost、roots）不是網格維度。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import yaml

PREFIX = "params."


def _scalar(v: Any) -> bool:
    return isinstance(v, (int, float, bool, str))


def config_param_names(repo: Path, strategy_id: str) -> set[str] | None:
    """strategies/<id>/config.yaml 的 params 區段裡的純量參數名；讀不到回 None。"""
    path = Path(repo) / "strategies" / str(strategy_id) / "config.yaml"
    if not path.is_file():
        return None
    try:
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return None
    params = cfg.get("params")
    if not isinstance(params, Mapping):
        return None
    return {k for k, v in params.items() if _scalar(v)}


def from_bundle_params(meta_params: Mapping[str, Any] | None) -> dict[str, Any]:
    """策略池 bundle 的 meta.params（= config.yaml params 實際值）→ ``params.<name>``。"""
    return {PREFIX + k: v for k, v in (meta_params or {}).items() if _scalar(v)}


def from_composed_graph(graph: Mapping[str, Any], names: set[str]) -> dict[str, Any]:
    """組合式 graph 的節點參數 → ``params.<name>``（只映射 config 有的名字、且值唯一者）。"""
    seen: dict[str, list[Any]] = {}
    for node in graph.get("nodes") or []:
        for k, v in (node.get("params") or {}).items():
            if k in names and _scalar(v):
                seen.setdefault(k, []).append(v)
    out = {}
    for k, values in seen.items():
        if all(v == values[0] for v in values):
            out[PREFIX + k] = values[0]
    return out


def bundle_from_inputs(inputs: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    bundle = (inputs or {}).get("StrategyBundle")
    return bundle if isinstance(bundle, Mapping) else None


def snapshot_for_graph_run(snapshot: Mapping[str, Any], inputs: Mapping[str, Any] | None,
                           repo: Path) -> tuple[str | None, dict[str, Any] | None]:
    """graph 執行的 (strategy_id, params)。判定不了就回 (strategy, None)，交給稽核 fail-closed。"""
    graph = snapshot.get("graph", snapshot) if isinstance(snapshot, Mapping) else {}
    bundle = bundle_from_inputs(inputs)
    if bundle is not None:                                  # 策略池 coarse graph
        window = bundle.get("window") or {}
        meta = bundle.get("meta") or {}
        sid = window.get("strategy_id") or meta.get("id")
        return (str(sid) if sid else None), from_bundle_params(meta.get("params"))
    sid = graph.get("strategy")
    if not sid:
        return None, None
    names = config_param_names(repo, sid)
    if names is None:                                       # 沒有 config.yaml 的 graph（例 llm_view_tx）
        return str(sid), None
    return str(sid), from_composed_graph(graph, names)


__all__ = ["PREFIX", "config_param_names", "from_bundle_params", "from_composed_graph",
           "snapshot_for_graph_run"]
