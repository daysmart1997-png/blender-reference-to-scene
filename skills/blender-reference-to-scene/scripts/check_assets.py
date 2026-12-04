"""Check per-asset design views, modelling briefs and editable library declarations."""
import argparse
from collections import Counter
import json
import sys
from pathlib import Path

from png_integrity import png_contents


def check_png(path):
    png_contents(path, verify_pixels=True)


def validate(manifest, stage, faces, require_view_pair=False):
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("assets"), list) or not data["assets"]:
        raise ValueError("manifest must contain a non-empty assets array")
    errors = []
    ids = set()
    view_owners = {}
    brief_owners = {}
    collection_owners = {}
    expected_instances = {}

    def existing_file(value, label):
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{label}: missing file path")
            return None
        path = (manifest.parent / value).resolve()
        if not path.is_file() or path.stat().st_size == 0:
            errors.append(f"{label}: missing or empty file {path}")
            return None
        return path

    def claim(owners, key, label):
        if key in owners:
            errors.append(f"{label}: already assigned to {owners[key]}")
        else:
            owners[key] = label

    if "reference" in data:
        existing_file(data["reference"], "reference")
    for index, asset in enumerate(data["assets"]):
        if not isinstance(asset, dict):
            errors.append(f"assets[{index}]: expected an asset object")
            continue
        asset_id = asset.get("id")
        if not isinstance(asset_id, str) or not asset_id.strip():
            errors.append(f"assets[{index}]: missing asset id")
            continue
        if asset_id in ids:
            errors.append(f"{asset_id}: duplicate asset id")
        ids.add(asset_id)
        if "expected_instances" in asset:
            quantity = asset["expected_instances"]
            if type(quantity) is not int or quantity < 0:
                errors.append(f"{asset_id}: expected_instances must be a non-negative integer")
            else:
                expected_instances[asset_id] = quantity
        # Older manifests use a single untyped set of views. Keep those usable.
        role = asset.get('views_role')
        if role not in (None, 'design', 'model'):
            errors.append(f'{asset_id}: views_role must be design or model')
        sets = {label: asset[key] for label, key in [('design', 'design_views'), ('model', 'model_views')]
                if key in asset}
        # Published project manifests used all three names for orthographic model reads.
        for key in ('check_views', 'checks', 'check'):
            value = asset.get(key)
            if isinstance(value, dict) and (key == 'check_views' or any(f in value for f in faces)):
                if 'model' in sets and sets['model'] != value:
                    errors.append(f'{asset_id}: conflicting model view sets ({key})')
                else:
                    sets['model'] = value
        if 'views' in asset:
            if role is None and asset.get('views_kind') == 'Blender 成品局部正交回读':
                role = 'model'
            label = role or ('design' if 'model' in sets else 'legacy')
            if label in sets and sets[label] != asset['views']:
                errors.append(f'{asset_id}: conflicting {label} view sets')
            else:
                sets[label] = asset['views']
        if require_view_pair and not {'design', 'model'} <= sets.keys():
            errors.append(f'{asset_id}: declare both design_views and model_views, or type legacy views with views_role')
        wanted = sets if stage == 'model' else {k: v for k, v in sets.items() if k != 'model'}
        if not wanted:
            errors.append(f'{asset_id}: no applicable views for {stage} stage')
        for kind, views in wanted.items():
            if not isinstance(views, dict):
                errors.append(f'{asset_id}/{kind}: expected a view object')
                continue
            for face in faces:
                label = f'{asset_id}/{kind}/{face}'
                path = existing_file(views.get(face), label)
                if path is not None:
                    claim(view_owners, path, label)
                    try:
                        check_png(path)
                    except (ValueError, OSError) as exc:
                        errors.append(f'{label}: {exc}')
        if stage in ("brief", "model"):
            path = existing_file(asset.get("brief"), f"{asset_id}/brief")
            if path is not None:
                claim(brief_owners, path, asset_id)
                if not path.read_text(encoding="utf-8").strip():
                    errors.append(f"{asset_id}: empty brief")
        if stage == "model":
            path = existing_file(asset.get("blend"), f"{asset_id}/blend")
            collection = asset.get("collection")
            if not isinstance(collection, str) or not collection.strip():
                errors.append(f"{asset_id}: missing Blender collection name")
            elif path is not None:
                if path.suffix.lower() != ".blend":
                    errors.append(f"{asset_id}: expected an editable .blend file")
                claim(collection_owners, (path, collection), asset_id)
    instances = data.get("instances", [])
    if not isinstance(instances, list):
        errors.append("instances: expected an array")
    else:
        counts = Counter()
        instance_owners = {}
        for index, instance in enumerate(instances):
            asset_id = instance.get("asset") if isinstance(instance, dict) else None
            if not isinstance(asset_id, str) or asset_id not in ids:
                errors.append(f"instances[{index}]: unknown asset ID {asset_id!r}")
                continue
            counts[asset_id] += 1
            if "id" in instance:
                placement = instance["id"]
                if not isinstance(placement, str) or not placement.strip():
                    errors.append(f"instances[{index}]: empty instance id")
                else:
                    claim(instance_owners, placement, f"instances[{index}] ({placement})")
        for asset_id, expected in expected_instances.items():
            if counts[asset_id] != expected:
                errors.append(f"{asset_id}: expected {expected} placements, listed {counts[asset_id]}")
    return len(ids), errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--stage", choices=("design", "brief", "model"), default="model")
    parser.add_argument("--faces", nargs=3, default=("front", "right", "top"),
                        help="Three distinct view keys when the project uses another projection convention")
    parser.add_argument("--require-view-pair", action="store_true", help="Require distinct declared design and model view sets for every asset.")
    args = parser.parse_args()
    if args.require_view_pair and args.stage != "model":
        parser.error("--require-view-pair applies to the model stage")
    if len(set(args.faces)) != 3:
        parser.error("--faces requires three distinct view keys")
    try:
        count, errors = validate(args.manifest.resolve(), args.stage, args.faces, args.require_view_pair)
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"{count} asset(s) checked through {args.stage}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
