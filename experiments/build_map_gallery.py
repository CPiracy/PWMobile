"""Build the GitHub map gallery from Git research and the local destination audit."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from pathlib import Path
import re


GALLERY = "map-gallery.md"
TRANSITIONS = "map-gallery-transitions.md"
SCREENSHOTS = "screenshots/map-acceptance"
WATER = f"{SCREENSHOTS}/height-controls/3553"
RECHECK = f"{SCREENSHOTS}/recheck"
AXES = ("x", "y", "z")
LAYERED = {34: "Нижний слой POLE", 146: "Верхний слой POLE", 451: "Средний слой POLE"}
FRAME_TABLE_HEADER = ("| Карта | Состояние с багом | После исправления |", "|---|---|---|")
ENTRY_STATUS = {
    "held_for_review": "Нужна проверка",
    "recorded_native_entry": "Ранее наблюдавшийся вход",
    "startup_control": "Сцена запуска",
    "static_grounded_candidate": "Статический кандидат",
}


@dataclass(frozen=True)
class Frame:
    path: str
    xyz: str | None
    caption: str

    def embed(self):
        caption = escape(self.caption)
        return f'{caption}<br><img src="{self.path}" width="360" alt="{caption}">'


def frame_table_row(title, before, after):
    bug = before.embed() if before else "Кадра с багом нет"
    fixed = after.embed() if after else "Подтверждённого кадра нет"
    return f"| {title} | {bug} | {fixed} |"


def md_cell(value):
    return escape(value.strip(), quote=False).replace("|", "&#124;") or "—"


def format_count(value):
    return format(value, ",").replace(",", " ")


def coordinates(row, prefix=""):
    return " / ".join(row[f"{prefix}{axis}"] for axis in AXES)


def compare_coordinates(value):
    return tuple(Decimal(axis.strip()) for axis in value.split("/"))


def read_table(path, delimiter):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source, delimiter=delimiter))


def read_scene_table(path):
    records = {}
    for row in read_table(path, "\t"):
        if row["Id"].isdigit():
            records[int(row["Id"])] = row
    return records


def read_capture_pass(evidence, heading):
    section = evidence.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    frames = {}
    for line in section.splitlines():
        if not re.match(r"^\| \d+ \|", line):
            continue
        scene, xyz, *details, link = (cell.strip() for cell in line.strip("|").split("|"))
        path = re.fullmatch(r"\[PNG\]\((.+\.png)\)", link)[1]
        frames[int(scene)] = Frame(path, xyz, details[0])
    return frames


def select_gallery(research, catalog, entries):
    evidence = (research / "map-evidence.md").read_text(encoding="utf-8")
    repeat = read_capture_pass(evidence, "Повтор 30 спорных точек на SwiftShader")
    mesa = read_capture_pass(evidence, "Все 30 спорных точек на Mesa llvmpipe")
    captures = {}
    historical = []
    for row in read_table(research / "map-live-results.tsv", "\t"):
        scene = int(row["scene_class"])
        xyz = coordinates(row, "target_")
        first = Frame(row["capture"], xyz, "Первый прогон · поверхность видна на SwiftShader")
        if scene in mesa and compare_coordinates(xyz) != compare_coordinates(mesa[scene].xyz):
            historical.append((scene, xyz, mesa[scene].xyz))

        if scene == 12:
            before = Frame("screenshots/bugs/archosaur-before.png", None,
                           "Под площадкой · при проверках Y 100.04 и 300.01 был виден чёрный пол")
            after = Frame("screenshots/bugs/archosaur-after.png", xyz,
                          "Верхняя площадка · Y 353.06 · пол виден после перезапуска")
        elif scene == 3553:
            before = Frame(f"{WATER}/default.png", xyz,
                           "Окружение по умолчанию · серый туман и бледная вода")
            after = Frame(f"{WATER}/normal.png", xyz,
                          "Окружение 232 · бирюзовый туман, видны вода и силуэты")
        elif scene == 618:
            before = Frame(first.path, xyz, "Чёрный грунт за круглой площадкой · SwiftShader")
            after = Frame(f"{RECHECK}/618-entry.png", xyz, "Видны трава и тропа за площадкой · Mesa llvmpipe")
        elif scene == 457:
            before = Frame(first.path, xyz, "Бирюзовые пятна на траве и частично видимое оформление")
            after = Frame(f"{RECHECK}/457-entry.png", xyz, "Повтор · видны постройки и вода в ограждённых бассейнах")
        elif scene == 5:
            before = None
            after = Frame(f"{SCREENSHOTS}/renderer/5-llvmpipe.png", xyz,
                          "Контроль · каменный пол виден на Mesa llvmpipe")
        elif scene == 735:
            before = None
            after = Frame(mesa[scene].path, mesa[scene].xyz,
                          "Контроль · штатная водная поверхность на Mesa llvmpipe")
        elif scene in mesa:
            base = repeat[scene] if scene in {4, 43, 44, 85, 93} else first
            path = f"{SCREENSHOTS}/renderer/43-swiftshader.png" if scene == 43 else base.path
            before = Frame(path, base.xyz, "Чёрный грунт у точки входа · SwiftShader")
            observation = mesa[scene].caption.split(", ")[0]
            after = Frame(mesa[scene].path, mesa[scene].xyz, f"{observation} · Mesa llvmpipe")
            if compare_coordinates(before.xyz) != compare_coordinates(after.xyz):
                raise ValueError(f"Mismatched paired assignments for scene {scene}")
        else:
            before = None
            after = first
        captures[scene] = (before, after)

    for scene, layer in LAYERED.items():
        x, _, z = (catalog[scene][f"Entry_{axis}"] for axis in AXES)
        y = entries[scene]["exact_float32_y"]
        path = f"{SCREENSHOTS}/layered/{scene}.png"
        caption = f"{layer} · поверхность видна"
        if scene == 451:
            path = f"{RECHECK}/451-side.png"
            caption = "После движения к краю · видны стены и соседняя площадка"
        captures[scene] = (None, Frame(path, f"{x} / {y} / {z}", caption))

    structure_entries = research / "map-structure-entries.tsv"
    if structure_entries.is_file():
        for row in read_table(structure_entries, "\t"):
            scene = int(row["scene_class"])
            if scene in captures:
                raise ValueError(f"Duplicate scene {scene} in the structure entry evidence")
            captures[scene] = (None, Frame(row["capture"], coordinates(row), row["caption"]))
    return captures, historical


def entry_documents(coverage, catalog, captures):
    documents = {}
    subsets = []
    ids = sorted(coverage)
    for start in range(0, len(ids), 500):
        subset = ids[start:start + 500]
        filename = f"map-gallery-entries-{start // 500 + 1:02}.md"
        label = f"{subset[0]}–{subset[-1]}"
        subsets.append(f"[Классы {label}]({filename}) · {len(subset)} строк")
        lines = [
            f"# Справочные входы Global · классы {label}", "",
            f"[Галерея карт]({GALLERY}) · [Порталы и переходы]({TRANSITIONS}) · [Повторная проверка трёх точек](map-visual-rechecks.md)", "",
            "Класс соответствует ID строки `SceneClass.Entry`. Этот указатель включает точки без кадров. Статус входа отражает оценку профиля. XYZ точек со снимками показаны в галерее. Одноимённые классы оцениваются отдельно. [Статическая матрица](map-coverage.tsv)", "",
            *FRAME_TABLE_HEADER,
        ]
        for scene in subset:
            status = ENTRY_STATUS[coverage[scene]["entry_status"]]
            name = md_cell(catalog[scene]["Name"])
            before, after = captures.get(scene, (None, None))
            lines.append(frame_table_row(f"**{name}**<br>Класс {scene}<br>{status}", before, after))
        documents[filename] = "\n".join(lines) + "\n"
    return documents, subsets


def transition_document(rows):
    counts = Counter(row["source"] for row in rows)
    lines = [
        "# Порталы и переходы Global", "", f"[Галерея карт]({GALLERY})", "",
        f"У всех {len(rows)} строк целевые XYZ остаются неизвестными. `TeleportFeiTian` хранит координаты исходного портала. У `Teleport` записаны XYZ исходного триггера и целевой класс. У `TeleportInScene` известны только ключи переходов. [Разбор таблиц](map-destinations.md)", "",
        f"В реестре {counts['TeleportFeiTian']} строк `TeleportFeiTian`, {counts['TeleportInScene']} строки `TeleportInScene` и {counts['Teleport']} строка `Teleport`.", "",
        "| Источник и ID записи | Класс отправления | Известный целевой класс |",
        "|---|---:|---:|",
    ]
    for row in rows:
        origin = row["xyz_scene_class"] or "—"
        target = row["target_scene_class"] or "—"
        lines.append(f"| `{row['source']}[{row['id']}]` | {origin} | {target} |")
    return "\n".join(lines) + "\n"


def gallery_document(catalog, captures, historical, subsets, entry_count, transition_count):
    paired = [scene for scene, (before, _) in captures.items() if before]
    unpaired = sorted(captures.keys() - set(paired))
    image_count = len(captures) + len(paired)
    render_pairs = len(set(paired) - {12, 457, 3553})
    lines = [
        "# Карты Global до и после исправлений", "",
        "Скриншоты из локального Global AppGallery 1.799.0 (17990), ASTC 3715. Галерея показывает только точки с кадрами. Связанные таблицы `map-gallery-entries-*.md` перечисляют все справочные входы по ID класса. В некоторых парах ракурс камеры различается. [Журнал назначения и кадров](map-evidence.md) · [Проверка отрисовки](terrain-rendering.md) · [Проверка построек](map-structure-checks.md)", "",
        f"В галерее {len(captures)} класса и {image_count} кадров. Среди {len(paired)} пар есть {render_pairs} сравнений SwiftShader с Mesa, смена окружения Water Zone, коррекция высоты Archosaur City и повтор Design Preview. Одиночных кадров — {len(unpaired)}.", "",
        "[Справочные входы и переходы](#реестр) · [История координат и ограничения](#координаты-и-ограничения) · [Повторная проверка трёх точек](map-visual-rechecks.md)", "",
        "## Сравнение кадров", "",
        *FRAME_TABLE_HEADER,
    ]
    for scene in sorted(paired) + unpaired:
        before, after = captures[scene]
        name = md_cell(catalog[scene]["Name"])
        description = f"`{after.xyz}`" if scene not in LAYERED else f"Справочные XYZ<br>`{after.xyz}`"
        if scene == 12:
            description = "`X 218.12 / Z 265.59`<br>Проверенная поправка высоты"
        lines.append(frame_table_row(f"**{name}**<br>Класс {scene}<br>{description}", before, after))

    changes = ", ".join(f"{scene} (`{old.split('/')[1].strip()}` → `{new.split('/')[1].strip()}`)"
                        for scene, old, new in historical)
    lines.extend([
        "", "## Координаты и ограничения", "",
        f"- Высоты Y в первоначальном назначении и повторе различаются у классов {changes}. Для этих классов в галерее стоят кадры с повторных назначений и совпадающим XYZ. [Первый прогон и повтор](map-evidence.md)",
        "- У Archosaur City класса 12 X/Z совпадают. На табличной Y 100.04 и на нижнем слое Y 300.01 сохранялся чёрный пол. На верхнем слое Y 353.06 видна площадка. [Замеры](navigation.md#высота-входа-в-archosaur-city)",
        f"- В Water Zone на одном `52.98 / 291.46 / 349.58` сравнивались окружения с одинаковым рендерером. В `8ca3dc8` добавлена проверка в рабочем окне на Mesa с десятью сохранёнными позициями и три контрольных ракурса с удержанием высоты. [Кадр Mesa]({WATER}/mesa.png) · [Ракурсы и замеры](terrain-rendering.md#контроль-с-удержанием-высоты)",
        f"- Crypt of Shadows (5) и Divine Realm (735) служат контролями. На ранних кадрах видны пол и водная поверхность соответственно. [Crypt of Shadows на SwiftShader]({SCREENSHOTS}/entry/5.png) · [Divine Realm на SwiftShader]({SCREENSHOTS}/swiftshader-repeat/735.png)",
        "- У LG - Basic (618) сравнение показывает грунт за площадкой на тех же XYZ. У Bottom Plane (451) кадр сделан после движения от входа к краю. У Design Preview (457) повтор показывает воду в бассейнах и окружающие постройки. Причина неполной отрисовки раннего кадра 457 открыта. [Кадры и замеры](map-visual-rechecks.md)",
        "- У 85, 93 и 800 первый отчёт оставлял визуальную оценку открытой. На показанных парах вокруг площадок различимы чёрные области на SwiftShader и текстуры на Mesa. Счёт, словарь и отчёт режима 800 остаются открытыми. [Первый отчёт](map-evidence.md) · [Проверка режима 800](bug-evidence.md)",
        "- Названия взяты из Global EN. Для класса 694 в таблице указано Painting of No Return. Журнал повтора называет этот же ID Windy Meadow. [Журнал повтора](map-evidence.md#повтор-30-спорных-точек-на-swiftshader)",
        "- Каждая пара относится к указанному классу и точке. Штатные пути входа, другие фазы и маршруты остаются в приёмке. [Критерии прогона](map-acceptance.md#критерий-прогона)",
        "", "## Реестр", "",
        f"Всего обследовано строк — {format_count(entry_count + transition_count)}. В реестре учтена {format_count(entry_count)} строка `SceneClass.Entry` по ID класса. У {format_count(entry_count - len(captures))} классов кадры точки входа отсутствуют в опубликованном наборе. Оставшиеся {transition_count} строк описывают отправление или ключи переходов. Их целевые XYZ ещё предстоит подтвердить. [Описание аудита](map-destinations.md)",
        "", *(f"- {item}" for item in subsets),
        f"- [Порталы и переходы]({TRANSITIONS}) · {transition_count} строк",
    ])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--scene-table", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    audit = read_table(args.audit, ",")
    entries = {int(row["id"]): row for row in audit if row["source"] == "SceneClass.Entry"}
    transitions = [row for row in audit if row["source"] != "SceneClass.Entry"]
    coverage = {int(row["scene_class"]): row for row in read_table(args.research / "map-coverage.tsv", "\t")}
    catalog = read_scene_table(args.scene_table)
    if len({(row["source"], row["id"]) for row in audit}) != len(audit):
        raise ValueError("Destination audit contains duplicate source and ID pairs")
    if entries.keys() != coverage.keys() or not entries.keys() <= catalog.keys():
        raise ValueError("Class IDs differ across the audit, coverage and display names")

    captures, historical = select_gallery(args.research, catalog, entries)
    if not captures.keys() <= entries.keys():
        raise ValueError("The gallery includes a class outside the audit")
    documents, subsets = entry_documents(coverage, catalog, captures)
    documents[TRANSITIONS] = transition_document(transitions)
    documents[GALLERY] = gallery_document(catalog, captures, historical, subsets, len(entries), len(transitions))
    for body in documents.values():
        for path in re.findall(r'(?<=\()screenshots/[^)]+\.png|(?<=src=")screenshots/[^\"]+\.png', body):
            if not (args.research / path).is_file():
                raise FileNotFoundError(path)

    args.output.mkdir(parents=True, exist_ok=True)
    for name, body in documents.items():
        (args.output / name).write_text(body, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
