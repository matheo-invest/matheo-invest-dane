"""Publish daily price workbooks while retaining each archived resource."""

from copy import deepcopy
from datetime import date, datetime
import hashlib
from pathlib import Path
import re
import shutil
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo


ROOT_DIR = Path(__file__).resolve().parent.parent
PAGES_BASE_URL = "https://matheo-invest.github.io/matheo-invest-dane"
DATASETS = {
    "MATHEO_INVEST_KLEBARK": "klebark",
    "MATHEO_INVEST_SZTABOWA": "sztabowa",
}
ARCHIVE_NAME = re.compile(r"ceny_(\d{4}-\d{2}-\d{2})\.xlsx")


def local_name(tag):
    return tag.split("}", 1)[-1]


def child(parent, name):
    for item in parent:
        if local_name(item.tag) == name:
            return item
    raise ValueError(f"Missing XML element: {name}")


def value(parent, name):
    return (child(parent, name).text or "").strip()


def resource_id(dataset_id, day):
    return f"{dataset_id}_{day:%Y%m%d}"


def resource_url(folder, day):
    return f"{PAGES_BASE_URL}/datasets/{folder}/archive/ceny_{day:%Y-%m-%d}.xlsx"


def build_resource(template, dataset_id, folder, day):
    """Clone metadata, changing only fields specific to the snapshot date."""
    res = deepcopy(template)
    template_day = value(template, "dataDate")
    new_day = day.isoformat()
    child(res, "extIdent").text = resource_id(dataset_id, day)
    child(res, "url").text = resource_url(folder, day)
    child(res, "dataDate").text = new_day
    for name in ("title", "description"):
        for element in child(res, name).iter():
            if element.text:
                element.text = element.text.replace(template_day, new_day)
    return res


def build(root_dir, today):
    xml_path = root_dir / "Matheo_Invest_dane.xml"
    md5_path = root_dir / "Matheo_Invest_dane.md5"
    tree = ET.parse(xml_path)
    root = tree.getroot()
    plans = []
    dataset_ids = set()
    all_ids = set()

    # Preflight both investments before writing any file.
    for dataset in root:
        if local_name(dataset.tag) != "dataset":
            continue
        dataset_id = value(dataset, "extIdent")
        if dataset_id not in DATASETS or dataset_id in dataset_ids:
            raise ValueError(f"Unexpected or duplicate dataset: {dataset_id}")
        dataset_ids.add(dataset_id)
        all_ids.add(dataset_id)
        folder = DATASETS[dataset_id]
        source = root_dir / "datasets" / folder / "ceny.xlsx"
        archive = source.parent / "archive"

        # Ensure the source is a readable Excel workbook.
        with ZipFile(source) as workbook:
            if "xl/workbook.xml" not in workbook.namelist() or workbook.testzip():
                raise ValueError(f"Invalid XLSX: {source}")

        dates = set()
        for path in archive.glob("ceny_*.xlsx"):
            match = ARCHIVE_NAME.fullmatch(path.name)
            if not match or not path.is_file() or path.stat().st_size == 0:
                raise ValueError(f"Invalid archive file: {path}")
            day = date.fromisoformat(match.group(1))
            if day > today:
                raise ValueError(f"Archive dated in the future: {path}")
            dates.add(day)
        dates.add(today)

        resources = child(dataset, "resources")
        existing = {}
        for res in resources:
            if local_name(res.tag) != "resource":
                raise ValueError(f"Unexpected element in resources: {res.tag}")
            day = date.fromisoformat(value(res, "dataDate"))
            ident = value(res, "extIdent")
            if (
                day in existing
                or ident in all_ids
                or ident != resource_id(dataset_id, day)
                or value(res, "url") != resource_url(folder, day)
                or day not in dates
            ):
                raise ValueError(f"Inconsistent existing resource: {ident}")
            existing[day] = res
            all_ids.add(ident)

        if not existing:
            raise ValueError(f"No resource template for {dataset_id}")

        template = existing[max(existing)]
        for day in sorted(dates - existing.keys()):
            res = build_resource(template, dataset_id, folder, day)
            ident = value(res, "extIdent")
            if ident in all_ids:
                raise ValueError(f"Duplicate identifier: {ident}")
            all_ids.add(ident)
            existing[day] = res

        # Preserve existing resources; order them by snapshot date.
        resources[:] = [existing[day] for day in sorted(existing)]
        plans.append((source, archive, dataset_id, len(existing)))

    if dataset_ids != set(DATASETS):
        raise ValueError(f"Missing configured dataset(s): {set(DATASETS) - dataset_ids}")

    # Only today's snapshot may be updated by another run on the same day.
    # Older archive files are never rewritten, deleted or backdated.
    for source, archive, dataset_id, count in plans:
        archive.mkdir(parents=True, exist_ok=True)
        snapshot = archive / f"ceny_{today.isoformat()}.xlsx"
        if not snapshot.exists() or snapshot.read_bytes() != source.read_bytes():
            shutil.copy2(source, snapshot)
        print(f"{dataset_id}: {count} resources")

    ET.indent(tree, space="  ")
    tree.write(xml_path, encoding="UTF-8", xml_declaration=True)
    digest = hashlib.md5(xml_path.read_bytes()).hexdigest().upper()
    md5_path.write_text(digest + "\n", encoding="UTF-8")
    print(f"Publication date: {today.isoformat()}; MD5: {digest}")
    total = sum(plan[3] for plan in plans)
    if total >= 950:
        print(f"::warning::XML contains {total} resources; plan a new source before 1000.")


if __name__ == "__main__":
    build(ROOT_DIR, datetime.now(ZoneInfo("Europe/Warsaw")).date())
