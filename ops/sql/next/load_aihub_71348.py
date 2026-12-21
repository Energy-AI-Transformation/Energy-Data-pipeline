# /// script
# dependencies = ["boto3==1.45.5"]
# ///
"""Publish every verified AI Hub 71348 TIFF and register its original annotation in DB3."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from itertools import islice
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

import boto3
from botocore.config import Config

from migrate import query, transaction

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from verify_aihub_71348 import classify, member_key

NAS = Path("/mnt/iscsi")
STORE = NAS / "pv-images"
ROOT = STORE / "aihub_71348"
CONFIG = Path.home() / ".config/energy-seaweedfs/s3.json"
DB3 = ("document-db", "postgres", "energy_document")
CLASSES = {"Solar panel": "solar_panel", "Roof": "roof",
           "Structure": "rooftop_structure", "Top": "rooftop_top"}
EXPECTED = {
    "Validation": {"sar": 134, "aerial_12cm": 2301, "aerial_25cm": 2362,
                   "roof_25cm": 1121, "top_25cm": 1215},
    "Training": {"sar": 1074, "aerial_12cm": 18408, "aerial_25cm": 18896,
                 "roof_25cm": 8970, "top_25cm": 9721},
}
RESOLUTION = {"sar": 1, "aerial_12cm": .12, "aerial_25cm": .25,
              "roof_25cm": .25, "top_25cm": .25}
PROVIDER = {"sar": "SIIS", "aerial_12cm": "한국항공촬영",
            "aerial_25cm": "국토지리정보원", "roof_25cm": "국토지리정보원",
            "top_25cm": "국토지리정보원"}
RESERVE = 30 * 1024**3


def check_nas():
    device = subprocess.check_output(
        ["findmnt", "-nrt", "ext4", "-M", str(NAS), "-o", "SOURCE"], text=True).strip()
    if (subprocess.check_output(["lsblk", "-ndro", "TRAN", device], text=True).strip() != "iscsi"
            or ROOT.resolve() != ROOT or ROOT.stat().st_dev != NAS.stat().st_dev
            or (STORE / ".seaweedfs").stat().st_dev != NAS.stat().st_dev):
        raise RuntimeError("NAS not mounted")


def client(role, workers=8):
    identities = json.loads(CONFIG.read_text())["identities"]
    (cred,) = (i["credentials"][0] for i in identities if i["name"] == role)
    return boto3.client("s3", endpoint_url="http://127.0.0.1:9000", region_name="us-east-1",
                        aws_access_key_id=cred["accessKey"], aws_secret_access_key=cred["secretKey"],
                        config=Config(proxies={}, s3={"addressing_style": "path"},
                                      max_pool_connections=workers, connect_timeout=10,
                                      read_timeout=120, retries={"mode": "standard", "max_attempts": 4}))


def group_code(name):
    if "1m급" in name and "sar" in name:
        return "sar"
    if "12cm급" in name and name.endswith("_solar_panel"):
        return "aerial_12cm"
    if "25cm급" in name:
        return {"solar_panel": "aerial_25cm", "roof": "roof_25cm",
                "top": "top_25cm"}[next(s for s in ("solar_panel", "roof", "top") if name.endswith("_" + s))]
    raise ValueError(f"unknown group {name}")


def archives():
    grouped = {}
    for split in EXPECTED:
        for path in sorted((ROOT / split).glob("*.zip")):
            _, role, name = classify(path.name)
            if role is None:
                continue
            group = group_code(name)
            found = grouped.setdefault((split, group), {})
            if role in found:
                raise ValueError(f"duplicate archive: {path.name}")
            found[role] = path
    if set(grouped) != {(s, g) for s, groups in EXPECTED.items() for g in groups}:
        raise ValueError("missing image group")
    for split, groups in EXPECTED.items():
        for group in groups:
            paths = grouped[(split, group)]
            if set(paths) != {"image", "label", "meta"}:
                raise ValueError(f"missing archive for {split}/{group}")
            yield split, group, paths


def members(archive):
    files = [m for m in archive.infolist() if not m.is_dir()]
    result = {member_key(m.filename): m for m in files}
    if len(result) != len(files):
        raise ValueError(f"duplicate member key: {Path(archive.filename).name}")
    return result


def read_json(archive, member):
    return json.loads(archive.read(member).decode("utf-8-sig"))


def record(split, group, paths, member, label, meta, label_member, meta_member):
    key = Path(member.filename).stem
    if not key.isalnum() or Path(member.filename).suffix.lower() != ".tif":
        raise ValueError(f"unexpected image name {member.filename}")
    if (member_key(label["file_name"]) != member_key(key)
            or member_key(meta["image_info"]["file_nm"]) != member_key(key)):
        raise ValueError(f"annotation or metadata name mismatch {key}")
    info = meta["image_info"]
    width, height = int(info["img_width"]), int(info["img_hight"])
    if min(width, height) <= 0 or info["org_rsoltn"] != {1: "1m급", .12: "12cm급", .25: "25cm급"}[RESOLUTION[group]]:
        raise ValueError(f"invalid resolution/dimensions {key}")
    if (info["photo_year"], info["img_provided"]) != (2021, PROVIDER[group]):
        raise ValueError(f"unexpected survey year/provider {key}")
    boxes = label["objects"]
    for box in boxes:
        points = box["points"]
        kind = box["annotation_type"]
        if (box["class_name"] not in CLASSES or kind not in ("box", "polygon")
                or not isinstance(points, list)
                or (len(points) != 4 if kind == "box" else len(points) < 6 or len(points) % 2)
                or any(type(p) not in (int, float) or not math.isfinite(p) for p in points)):
            raise ValueError(f"invalid annotation {key}")
    modality = "sar" if group == "sar" else "aerial"
    survey = f"{split} SAR 1m" if group == "sar" else f"{split} {group}"
    metadata = dict(meta, archive_path=str(paths["image"].relative_to(STORE)),
                    archive_member=member.filename, archive_crc32=member.CRC, archive_member_size=member.file_size,
                    label_archive_path=str(paths["label"].relative_to(STORE)),
                    label_archive_member=label_member.filename,
                    metadata_archive_path=str(paths["meta"].relative_to(STORE)),
                    metadata_archive_member=meta_member.filename)
    return dict(key=key, path=f"aihub_71348/{split}/{group}/{key}.tif",
                survey=survey, split="train" if split == "Training" else "validation",
                platform="satellite" if group == "sar" else "aerial",
                provider=PROVIDER[group], modality=modality, resolution=RESOLUTION[group],
                width=width, height=height, metadata=metadata, boxes=boxes)


def records(split, group, paths, image_zip, label_zip, meta_zip):
    inputs, labels, metas = (members(z) for z in (image_zip, label_zip, meta_zip))
    if not (inputs.keys() == labels.keys() == metas.keys()) or len(inputs) != EXPECTED[split][group]:
        raise ValueError(f"archive count/name mismatch {split}/{group}")
    for key, member in inputs.items():
        row = record(split, group, paths, member,
                     read_json(label_zip, labels[key])["Learning Data Info"],
                     read_json(meta_zip, metas[key]), labels[key], metas[key])
        yield member, row


def object_sizes(reader):
    return {obj["Key"]: obj["Size"]
            for page in reader.get_paginator("list_objects_v2").paginate(Bucket=STORE.name, Prefix="aihub_71348/")
            for obj in page.get("Contents", [])}


def publish(image_zip, member, row, writer, reader, sizes, registered):
    existing = registered.get(row["path"])
    # A committed row records a completed read-back. Reuse it on restart when the
    # verified source member and object size still match.
    if (existing and sizes.get(row["path"]) == member.file_size
            and all(existing["metadata"].get(k) == row["metadata"][k]
                    for k in ("archive_path", "archive_member", "archive_crc32", "archive_member_size"))):
        row["sha256"] = existing["sha256"]
        return row
    body = image_zip.read(member)
    digest = sha256(body).hexdigest()
    row["sha256"] = digest
    target = dict(Bucket=STORE.name, Key=row["path"])
    if row["path"] not in sizes:
        writer.put_object(**target, Body=body, ContentType="image/tiff", IfNoneMatch="*")
    with closing(reader.get_object(**target)["Body"]) as response:
        actual = sha256()
        for block in iter(lambda: response.read(1024**2), b""):
            actual.update(block)
        if actual.hexdigest() != digest:
            raise ValueError(f"object checksum mismatch {row['path']}")
    return row


REGISTER_BATCH = """
GRANT SELECT ON pg_temp.incoming TO document_writer;
SET LOCAL ROLE document_writer;
LOCK image.survey IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE ds int; v_survey bigint; spec jsonb;
BEGIN
    SELECT dataset_id INTO STRICT ds FROM source.dataset WHERE url LIKE '%dataSetSn=71348';
    SELECT j INTO spec FROM pg_temp.incoming LIMIT 1;
    SELECT survey_id INTO v_survey FROM image.survey WHERE dataset_id=ds AND survey_name=spec->>'survey';
    IF v_survey IS NULL THEN
        INSERT INTO image.survey(dataset_id,survey_name,captured_on,captured_precision,platform,image_provider,split)
        VALUES(ds,spec->>'survey','2021-01-01','year',spec->>'platform',spec->>'provider',spec->>'split')
        RETURNING survey_id INTO v_survey;
    END IF;
    UPDATE image.survey SET captured_on='2021-01-01',captured_precision='year',image_provider=spec->>'provider'
    WHERE survey_id=v_survey AND captured_on IS NULL AND image_provider IS NULL;
    ASSERT (SELECT captured_on='2021-01-01' AND captured_precision='year'
                   AND image_provider=spec->>'provider' AND platform=spec->>'platform' AND split=spec->>'split'
            FROM image.survey WHERE survey_id=v_survey), 'survey does not match source';
    WITH added AS (
        INSERT INTO image.image(survey_id,source_file_name,file_path,file_sha256,modality,
                                width_px,height_px,ground_resolution_m,metadata)
        SELECT v_survey,j->>'key',j->>'path',j->>'sha256',j->>'modality',
               (j->>'width')::int,(j->>'height')::int,(j->>'resolution')::float8,j->'metadata'
        FROM pg_temp.incoming
        ON CONFLICT (survey_id,source_file_name) DO NOTHING
        RETURNING image_id,source_file_name
    )
    INSERT INTO image.label(image_id,label_class,label_class_raw,region_type,region_points,attributes,label_source)
    SELECT image_id, CASE b->>'class_name'
        WHEN 'Solar panel' THEN 'solar_panel' WHEN 'Roof' THEN 'roof'
        WHEN 'Structure' THEN 'rooftop_structure' WHEN 'Top' THEN 'rooftop_top' END,
        b->>'class_name',b->>'annotation_type',b->'points',b-'points','dataset_original'
    FROM added JOIN pg_temp.incoming ON source_file_name=j->>'key', jsonb_array_elements(j->'boxes') b;
    ASSERT NOT EXISTS (
        SELECT FROM pg_temp.incoming LEFT JOIN image.image i
          ON i.survey_id=v_survey AND i.source_file_name=j->>'key'
        WHERE i.image_id IS NULL OR i.file_path IS DISTINCT FROM j->>'path'
           OR i.file_sha256 IS DISTINCT FROM j->>'sha256'
           OR i.width_px IS DISTINCT FROM (j->>'width')::int OR i.height_px IS DISTINCT FROM (j->>'height')::int
           OR i.modality IS DISTINCT FROM j->>'modality'
           OR i.ground_resolution_m IS DISTINCT FROM (j->>'resolution')::float8
    ), 'existing image does not match source';
    UPDATE image.image i SET metadata=coalesce(i.metadata,'{}'::jsonb)|| (j->'metadata')
    FROM pg_temp.incoming WHERE i.survey_id=v_survey AND i.source_file_name=j->>'key'
      AND NOT coalesce(i.metadata,'{}'::jsonb) @> (j->'metadata');
    ASSERT NOT EXISTS (
        WITH expected AS (
            SELECT j->>'key' AS name, b AS obj FROM pg_temp.incoming,jsonb_array_elements(j->'boxes') b
        ), actual AS (
            SELECT i.source_file_name AS name, l.attributes||jsonb_build_object('points',l.region_points) AS obj
            FROM pg_temp.incoming JOIN image.image i ON i.survey_id=v_survey AND i.source_file_name=j->>'key'
            JOIN image.label l USING(image_id) WHERE l.label_source='dataset_original'
        )
        (SELECT * FROM expected EXCEPT ALL SELECT * FROM actual)
        UNION ALL (SELECT * FROM actual EXCEPT ALL SELECT * FROM expected)
    ), 'existing labels do not match source';
END $$;
"""


def register(rows, run_id=None, count=None):
    with transaction(DB3) as (send, _):
        send("CREATE TEMP TABLE incoming(j jsonb); COPY incoming FROM STDIN;")
        for row in rows:
            send(json.dumps(row, ensure_ascii=False, allow_nan=False).replace("\\", "\\\\"))
        send(r"\.")
        send(REGISTER_BATCH)
        if run_id is not None:
            send(f"UPDATE source.collection_run SET item_count={count} WHERE run_id={run_id};")


def batches(iterable, size):
    iterator = iter(iterable)
    while batch := list(islice(iterator, size)):
        yield batch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--check", action="store_true", help="validate all metadata and labels without uploading")
    parser.add_argument("--limit", type=int, help="process at most this many images (staging test)")
    args = parser.parse_args()
    if not 1 <= args.workers <= 16 or not 1 <= args.batch_size <= 256 or (args.limit is not None and args.limit < 1):
        parser.error("invalid workers, batch size or limit")
    check_nas()
    groups = list(archives())
    writer = reader = None
    sizes, registered = {}, {}
    run_id = None
    if not args.check:
        writer, reader = client("ingest", args.workers), client("reader", args.workers)
        sizes = object_sizes(reader)
        committed = query(DB3, """
            SELECT json_build_object('path',file_path,'sha256',file_sha256,'metadata',metadata)::text
            FROM image.image WHERE file_path LIKE 'aihub_71348/%'
        """).splitlines()
        registered = {row["path"]: row for row in map(json.loads, committed)}
        needed = 0
        for split, group, paths in groups:
            with ZipFile(paths["image"]) as archive:
                for member in members(archive).values():
                    key = f"aihub_71348/{split}/{group}/{Path(member.filename).stem}.tif"
                    if key not in sizes:
                        needed += member.file_size
        if shutil.disk_usage(STORE).free < needed + RESERVE:
            raise RuntimeError("insufficient space on shared NAS")
        print(f"NAS free {shutil.disk_usage(STORE).free / 1024**3:.1f} GiB; remaining image bytes {needed / 1024**3:.1f} GiB", flush=True)
    total, annotations = 0, 0
    if not args.check and args.limit is None:
        run_id = int(query(DB3, """
            SET ROLE document_writer;
            INSERT INTO source.collection_run(dataset_id,started_at,item_count)
            SELECT dataset_id,now(),0 FROM source.dataset WHERE url LIKE '%dataSetSn=71348'
            RETURNING run_id
        """))
    status = "partial"
    def save(rows, count, message):
        register(rows, run_id, count)
        print(message, flush=True)

    try:
        with ThreadPoolExecutor(max_workers=args.workers) as pool, ThreadPoolExecutor(max_workers=1) as db_pool:
            pending = None
            for split, group, paths in groups:
                count = 0
                with ZipFile(paths["image"]) as images, ZipFile(paths["label"]) as labels, ZipFile(paths["meta"]) as metas:
                    items = records(split, group, paths, images, labels, metas)
                    for batch in batches(items, args.batch_size):
                        if args.limit is not None:
                            batch = batch[:args.limit - total]
                        count += len(batch)
                        total += len(batch)
                        annotations += sum(len(row["boxes"]) for _, row in batch)
                        message = (f"{split}/{group}: {count}/{EXPECTED[split][group]} | "
                                   f"verified {total}/64202 images, {annotations} labels")
                        if args.check:
                            if count == EXPECTED[split][group]:
                                print(message, flush=True)
                        else:
                            if shutil.disk_usage(STORE).free < RESERVE + sum(m.file_size for m, _ in batch):
                                raise RuntimeError("NAS reserve reached")
                            rows = list(pool.map(lambda pair: publish(images, *pair, writer, reader, sizes, registered), batch))
                            if pending is not None:
                                pending.result()
                            pending = db_pool.submit(save, rows, total, message)
                        if args.limit is not None and total == args.limit:
                            if pending is not None:
                                pending.result()
                            return
            if pending is not None:
                pending.result()
        assert total == 64202
        if not args.check:
            db_paths = set(query(DB3, "SELECT file_path FROM image.image WHERE file_path LIKE 'aihub_71348/%'").splitlines())
            if len(db_paths) != 64202 or set(object_sizes(reader)) != db_paths:
                raise RuntimeError("final image reconciliation failed")
            label_count = query(DB3, """SELECT count(*) FROM image.label l JOIN image.image i USING(image_id)
                                    WHERE i.file_path LIKE 'aihub_71348/%' AND l.label_source='dataset_original'""")
            if int(label_count) != annotations:
                raise RuntimeError("final label count mismatch")
        status = "success"
    finally:
        if run_id is not None:
            query(DB3, f"""SET ROLE document_writer;
                UPDATE source.collection_run SET finished_at=now(),status='{status}' WHERE run_id={run_id}""")
    print(f"Complete: {total} images, {annotations} labels", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, AssertionError):
        import traceback
        traceback.print_exc()
        sys.exit(2)
