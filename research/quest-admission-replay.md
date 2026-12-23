# Воспроизведение исследования v5

[Выводы и границы расчёта](quest-admission-study.md) · [Решения по архитектуре](quest-architecture.md)

Проверено на [6b8a7329](https://github.com/CPiracy/PWMobile/tree/6b8a7329) с Python 3.14 и комплектом JD ASTC 3715. Запускать в Bash из корня репозитория в окружении `prototype/.venv`. Внешние таблицы, профили с путями к ним и состояние персонажей не входят в репозиторий. Для повторного анализа достаточно переменных `CDN` (корень с `UpdateResPackage`) и `PROFILE` (каталог уже собранного пакета). Оба пути абсолютные.

## Подготовка

Для новой сборки подготовьте `BASE`, `MASK` и `CDN` по [инструкции профиля](../prototype/config/README.md#price-and-release-local-npc-jobs). При наличии предыдущей версии задайте `PREVIOUS_BALANCE` путём к её `balance.toml`. Выполните первый фрагмент до получения `base.json` включительно. Продолжите с [пакетной сборки](../prototype/config/README.md#admit-npc-jobs-in-batches) по строку `export PWM_ACCEPTANCE_PROFILE` включительно. Выполняйте команды в одной оболочке. Для анализа задайте `export PROFILE="$batch"` и вернитесь из `prototype` в корень. Запуск `make` нужен только для отдельного контроля исполнения.

Для побайтного сравнения двух сборок с одинаковыми входами задайте `REFERENCE` путём к исходному пакету. Проверка не сравнивает машинные пути в профилях мира. При отличиях сначала сверяйте версию ресурсов, входные TOML и набор правил, переданный в `--preserve-balance`.

```bash
for file in rules.toml rewards.toml balance.toml reserve-rewards.toml reserve-fallback.toml \
    shared-copy-rules-4.toml training-bag.toml audit.json batch.json remaining.json
do
    cmp "$REFERENCE/$file" "$PROFILE/$file" || exit 1
done
```

## Выборка и эксперимент с допуском

Сценарий только читает снимок. В качестве уже включённых узлов он берёт серверные ID каталога за вычетом остатка. Клиентские шаги внутри маршрута не становятся самостоятельными серверными родителями. В `Route` восстановлен кортеж предшественников. В JSON он хранится массивом, а сравнение списка с кортежем в Python дало бы ложный отказ даже для прямой связи.

```bash
export PYTHONPATH="$PWD/prototype/src:$PWD/experiments"
python -B - <<'PY'
import json
import os
import tomllib
from collections import Counter
from dataclasses import replace
from pathlib import Path

from compile_quest_batches import ACTIONS
from quest_batch_routes import Route, select_chains
from pwm.config.mission_catalog import localized_rows, progress_counts, read_mission_links
from pwm.config.mission_pickups import load_pickup_prerequisites

profile = Path(os.environ["PROFILE"])
cdn = Path(os.environ["CDN"])
batch = json.loads((profile / "batch.json").read_text())
audit = json.loads((profile / "audit.json").read_text())
plan = tomllib.loads((profile / "balance.toml").read_text())
pending = {int(k): row for k, row in batch["pending"].items()}
links = read_mission_links(cdn)
server = {k for k, (client, _, _) in links.items() if not client}
existing = server - pending.keys()
offers = {k for k, row in pending.items() if row["offer"] is not None}


def restore(data):
    """Restore the tuple used by the selector for strict parent comparisons.

    Args:
        data: Serialized dependency record.

    Returns:
        The route with the original parent order.
    """
    return Route(**{**data, "parents": tuple(data["parents"])})


routes = {k: restore(row["dependency"]) for k, row in pending.items()}
records = {r["mission_id"]: r for r in audit["missions"]}
assert records.keys() == pending.keys() <= server
assert len(existing) + audit["remaining_missing"] == len(server)
assert set(map(int, plan["offers"])) <= existing
assert len(plan["offers"]) == audit["newly_configured"]
assert not audit["offered_but_missing"] and not audit["configured_without_offer"]
print("catalog", len(links), len(server), len(existing), len(pending))


broad = {k for k, row in pending.items() if row["goal"] in ACTIONS}
bare = {k for k, row in records.items() if row["offer_action_supported"]}
print("passes", batch["previous"], batch["additions_per_pass"], len(plan["offers"]))
print("actions", len(broad), len(bare), len(offers), len(bare & offers))
print("bound only", Counter(pending[k]["goal"] for k in offers - bare))
print("matrix", Counter((k in offers, bool(routes[k].blocked)) for k in pending))
print("gates", Counter(v.blocked for v in routes.values()))
print("held", Counter(pending[k]["reason"] for k in offers))
print("binding", Counter(pending[k]["reason"] for k in broad - offers).most_common(6))
print("logic 7", len({r["goal"]["kind"] for r in records.values() if r["logic_type"] == 7}))

waiting = batch["forecast"]["by_blocker"]
uses = Counter(key for keys in waiting.values() for key in keys)
print("forecast", len(waiting), uses.total(), len(uses), sorted(k for k in uses if uses[k] > 1))
groups = Counter(r["frontier_path"][-1] for r in records.values() if r["frontier_path"])
print("same grouping", {str(k): v for k, v in groups.items()} == batch["frontier"]["groups"])
largest = set(sorted(groups, key=lambda k: (-groups[k], k))[:5])
members = {k for k, r in records.items() if r["frontier_path"] and r["frontier_path"][-1] in largest}
print("frontier", len(groups), sum(groups.values()), len(audit["without_frontier_path"]))
print("top five", sorted(largest), len(members), len({pending[k]["goal"] for k in members}),
      len(members & offers), sorted(largest & set(map(int, waiting))))

tables = cdn / "UpdateResPackage/ResData"
for name in "MisBase MisDialog MisDictionary PickItems MisAction MisLimit MisBonus MisEventTrigger".split():
    print(name, len(list(tables.glob(f"*/Table/{name}_JD.txt"))))
triggers = {k for k, v in routes.items() if v.blocked == "trigger"}
details = localized_rows(cdn, "MisBase", triggers, ("AutoAcceptTrigerType", "AutoComit"))
print("trigger", Counter(row["AutoAcceptTrigerType"] for row in details.values()))
print("pickup", progress_counts(cdn, {278, 699, 900}))
print("action", localized_rows(cdn, "PickItems", {95}, ("ActionId",)))
for key in (277, 278, 699, 900):
    try:
        load_pickup_prerequisites(cdn, {key: "cdn"})
        print(key, "ok")
    except ValueError as error:
        print(key, str(error))

for name in ("reserve-fallback", "reserve-rewards"):
    reserve = tomllib.loads((profile / f"{name}.toml").read_text())
    print(name, {k: len(v) for k, v in reserve.items()})
print("shared", sorted(i for i, r in records.items() if r["references"]["bonus_id"] == 5637))
rewards = tomllib.loads((profile / "rewards.toml").read_text())["rewards"]
for path in ((395, 138, 261), (395, 251, 267), (2915, 2930), (2915, 2931), (5611, 5613)):
    print(path, [sum(rewards[str(k)][unit] for k in path) for unit in ("experience", "silver")])


def project(assumed, candidates):
    """Select IDs for a structural scenario without checking actions.

    Args:
        assumed: Dependency gates to ignore in this diagnostic.
        candidates: New mission IDs that may appear along the path.

    Returns:
        Newly selected IDs in the frozen graph.
    """
    graph = {k: replace(v, blocked=None) if v.blocked in assumed else v
             for k, v in routes.items()}
    ids, _ = select_chains(graph, candidates, lambda *_: None, existing=existing)
    return set(ids)


gates = ["unapproved_entry", "trigger", "client_condition", "competing_automatic"]
baseline = project([], pending)
for i in range(len(gates) + 1):
    case = gates[:i]
    ids = project(case, pending)
    print(i, len(ids), len(ids & offers), len(project(case, offers)))
for key in sorted(project([], offers)):
    print("path", key, pending[key]["reason"], routes[key].parents)
single = [project([gate], pending) - baseline for gate in gates]
print("individual", list(map(len, single)), "combined only",
      len(ids - baseline - set().union(*single)))
all_gates = {v.blocked for v in routes.values() if v.blocked}
all_ids = project(all_gates, pending)
print("all gates", len(all_ids), len(all_ids & offers), len(project(all_gates, offers)))
print("known families", len(project(gates, broad)))
for goal in "speak combat_encounter defeat reach read_message survey choose_branch".split():
    pool = offers | {k for k, r in pending.items() if r["goal"] == goal}
    print(goal, [len(project(case, pool) - project(case, offers)) for case in ([], gates)])


def grow(assumed, steps):
    """Expand candidate sets by the largest marginal structural gain.

    Args:
        assumed: Dependency gates to ignore in this diagnostic.
        steps: Maximum number of goal families to add.
    """
    allowed = set(offers)
    previous = project(assumed, allowed)
    groups = {}
    for key in pending.keys() - offers:
        groups.setdefault(pending[key]["goal"], set()).add(key)
    for _ in range(steps):
        gains = {goal: len(project(assumed, allowed | group) - previous)
                 for goal, group in groups.items()}
        goal = min(gains, key=lambda g: (-gains[g], g))
        if not gains[goal]:
            break
        allowed.update(groups.pop(goal))
        previous = project(assumed, allowed)
        print(goal, gains[goal], len(previous))


grow(gates, 7)
PY
```

Для v5 первые строки дают `3667 2747 165 2582`, `60 [45, 7, 0] 112` и `1707 992 230 208`. Строки 0–4 дают соответственно `83 14 7`, `443 31 18`, `626 36 18`, `788 50 20`, `903 67 20`. Контроль всех групп даёт `1232 85 20`. В конце выводятся приросты при последовательном расширении набора целей. В другой версии сравните и ID через разность множеств `project(...)`. Равное число заданий может скрывать выпадение старого пути.

## Альтернативный вход

Синтетический граф содержит ребро `2 → 3` и условие `1 ИЛИ 3` для допуска к 2. Сравнение изолирует различие двух алгоритмов. Когда 1 недоступен, оба должны отказать. Когда 1 уже сдан, достижимы 2 и затем 3.

```bash
PYTHONPATH="$PWD/prototype/src:$PWD/experiments" python -B - <<'PY'
from quest_batch_routes import Route, select_chains
from quest_dependencies import analyze

for initial in (False, True):
    routes = {
        2: Route("alternatives", (1, 3), {"prerequisite_alternatives": [1, 3]}),
        3: Route("direct", (2,)),
    }
    prior = {1} if initial else set()
    rules = {1: {}, 2: {"any_of": [1, 3]}, 3: {"all_of": [2]}}
    graph = analyze(rules, completed=prior, blocked={1} - prior)
    order, held = select_chains(routes, routes, lambda *_: None, existing=prior)
    print(initial, [graph[i]["status"] for i in [2, 3]], order, held)
PY
```

На версии v5 `analyze` возвращал два `blocked`, затем два `reachable`. В обоих случаях `select_chains` возвращал пустой порядок и `cyclic_dependency` для 2 и 3.

В [сборке v6](quest-batch-v6.md) этот же пример без сданного 1 возвращает пустой порядок и `pending_parent` для обоих заданий. Со сданным 1 получены порядок `[2, 3]` и пустой словарь отказов. Обязательные совместные условия проверяются отдельно.

## Интерпретация

Любая новая строка допуска требует повторной компиляции и проверки фактической загрузки. У модели здесь пустая проверка `check`. Она не исполняет действий, не выбирает роль, не измеряет доход и не включает неизвестные правила в рабочий профиль. Суммы наград приведены только для конкретных участков пути. Исполнение с повторным входом проверяет [отдельный сценарий](../prototype/tests/game/acceptance_starts.py).
