"""Convert locally licensed JRDB PCD and 3D labels into WaveFlow Studio JSON.

Run from checkout: python -m tools.jrdb_to_waveflow --help

The manifest must explicitly specify the transforms from each raw LiDAR cloud
to the JRDB annotation frame. This avoids inventing extrinsics or pretending
that upper/lower Velodyne coordinate frames coincide. Use supplied calibration
and synchronize cloud filenames with the chosen label key; poses and ground
heights are user-supplied. Do not publicly redistribute output without complying
with JRDB's license.
"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np

from app.studio_jrdb import (LICENSE, MAX_FRAMES, MAX_POINTS_FRAME,
                             MAX_TOTAL_POINTS, SCHEMA, SOURCE_URL, _parse_dataset)


def _hash_file(path):
    digest = sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pcd_xyz(path):
    """Read PCD ASCII or uncompressed binary; optional Open3D for compressed."""
    with path.open("rb") as f:
        header = {}
        for _ in range(100):
            raw = f.readline(65536)
            if not raw:
                raise ValueError(f"{path}: missing PCD DATA")
            parts = raw.decode("ascii").strip().split()
            if not parts or parts[0].startswith("#"):
                continue
            header[parts[0].upper()] = parts[1:]
            if parts[0].upper() == "DATA":
                break
        else:
            raise ValueError(f"{path}: too many PCD header lines")
        fields = header["FIELDS"]
        sizes = list(map(int, header["SIZE"]))
        types = header["TYPE"]
        count = list(map(int, header.get("COUNT", ["1"] * len(fields))))
        n = int(header["POINTS"][0])
        if not (1 <= n <= 2_000_000 and len(fields) == len(sizes) == len(types) == len(count)
                and len(set(fields)) == len(fields) and all(1 <= c <= 32 for c in count)
                and all(field in fields and count[fields.index(field)] == 1 for field in ("x", "y", "z"))):
            raise ValueError(f"{path}: invalid/unsupported PCD XYZ layout")
        datamode = header["DATA"][0]
        if datamode == "ascii":
            data = np.loadtxt(f, dtype=float, ndmin=2)
            if data.shape != (n, sum(count)):
                raise ValueError(f"{path}: PCD ASCII count mismatch")
            columns = np.cumsum([0] + count[:-1])
            return data[:, [columns[fields.index(k)] for k in ("x", "y", "z")]]
        if datamode == "binary":
            dtype_map = {("F",4):"<f4", ("F",8):"<f8", ("I",1):"i1", ("I",2):"<i2",
                         ("I",4):"<i4", ("I",8):"<i8", ("U",1):"u1", ("U",2):"<u2",
                         ("U",4):"<u4", ("U",8):"<u8"}
            # PCD binary fields are packed consecutively.
            dtype = np.dtype([(name, dtype_map[(kind,size)], () if c==1 else (c,))
                              for name,kind,size,c in zip(fields,types,sizes,count)])
            data = np.fromfile(f, dtype=dtype, count=n)
            if len(data) != n:
                raise ValueError(f"{path}: truncated PCD payload")
            return np.column_stack([data[k] for k in ("x", "y", "z")]).astype(float)
        if datamode != "binary_compressed":
            raise ValueError(f"{path}: unsupported PCD DATA {datamode}")
    try:
        import open3d as o3d
    except ImportError as exc:
        raise ValueError(f"{path}: compressed PCD requires optional 'open3d' (pip install open3d)") from exc
    return np.asarray(o3d.io.read_point_cloud(str(path)).points, dtype=float)


def _transform(points, rpy_deg, translation_m):
    rpy, t = np.asarray(rpy_deg, dtype=float), np.asarray(translation_m, dtype=float)
    if rpy.shape != (3,) or t.shape != (3,) or not (np.isfinite(rpy).all() and np.isfinite(t).all()):
        raise ValueError("each cloud needs finite rotation_rpy_deg XYZ and translation_m XYZ")
    r,p,y = np.radians(rpy)
    rx = np.array([[1,0,0],[0,np.cos(r),-np.sin(r)],[0,np.sin(r),np.cos(r)]])
    ry = np.array([[np.cos(p),0,np.sin(p)],[0,1,0],[-np.sin(p),0,np.cos(p)]])
    rz = np.array([[np.cos(y),-np.sin(y),0],[np.sin(y),np.cos(y),0],[0,0,1]])
    return points @ (rz @ ry @ rx).T + t


def _labels(path, key):
    source = json.loads(path.read_text(encoding="utf-8"))["labels"]
    targets = source[key]  # Absence is never silently treated as a negative frame.
    boxes = []
    for entry in targets:
        if not str(entry["label_id"]).startswith("pedestrian:"):
            continue
        box = entry["box"]
        # The dataset paper Sec 4.2 defines center of cuboid + size + yaw.
        # no_eval is deliberately retained as a box here; not official AP.
        boxes.append({"center": [box["cx"], box["cy"], box["cz"]],
                      "size": [box["l"], box["w"], box["h"]],
                      "yaw_deg": math.degrees(box["rot_z"])})
    return boxes


def convert(root, manifest, points_per_frame=6000):
    """Fixed sensor-range subsampling only; no crop by held-out annotations."""
    root = Path(root)
    frames = manifest["frames"]
    if not 2 <= len(frames) <= MAX_FRAMES:
        raise ValueError(f"manifest needs 2–{MAX_FRAMES} frames")
    if not 12 <= points_per_frame <= MAX_POINTS_FRAME:
        raise ValueError(f"points-per-frame must be 12–{MAX_POINTS_FRAME}")
    calibration_note = manifest["calibration_note"]
    if not isinstance(calibration_note,str) or not calibration_note.strip():
        raise ValueError("manifest must state calibration_note")
    limit = min(points_per_frame, MAX_TOTAL_POINTS // len(frames))
    output = {"schema": SCHEMA, "source": "JRDB", "source_kind": manifest.get("source_kind", "jrdb"),
              "source_url": SOURCE_URL, "license": LICENSE,
              "sequence_split": manifest["sequence_split"], "frames": [],
              "conversion": {"calibration_note": calibration_note,
                             "method": "point-only finite/range filter then evenly spaced source-row indices",
                             "point_limit_per_frame": limit, "provenance": []}}
    for f in frames:
        clouds = f["clouds"]
        if not isinstance(clouds, list) or not 1 <= len(clouds) <= 2:
            raise ValueError("each frame requires one or two aligned LiDAR clouds")
        chunks, cloud_meta = [], []
        for spec in clouds:
            file = root / spec["file"]
            p = _pcd_xyz(file)
            p = _transform(p,spec["rotation_rpy_deg"],spec["translation_m"])
            chunks.append(p)
            cloud_meta.append({"file":spec["file"], "sha256":_hash_file(file),
                               "rotation_rpy_deg":spec["rotation_rpy_deg"],
                               "translation_m":spec["translation_m"]})
        points = np.concatenate(chunks)
        points = points[np.isfinite(points).all(axis=1)]
        points = points[(np.linalg.norm(points[:,:2],axis=1)<=25) &
                        (np.abs(points[:,2])<=20)]
        if len(points) > limit:
            points = points[np.linspace(0,len(points)-1,limit,dtype=int)]
        path = root / f.get("label_file", f"labels/labels_3d/{f['sequence']}.json")
        boxes = _labels(path, f["label_key"])
        output["frames"].append({"sequence": f["sequence"], "frame_id": f["frame_id"],
                                 "points": np.round(points,4).tolist(), "boxes":boxes,
                                 "sensor_to_world": f["sensor_to_world"],
                                 "ground_z_m": f["ground_z_m"]})
        output["conversion"]["provenance"].append({"sequence":f["sequence"],"frame_id":f["frame_id"],
                            "clouds":cloud_meta, "labels_sha256":_hash_file(path),"label_key":f["label_key"]})
    _parse_dataset(output)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",required=True,type=Path,help="Extracted, locally licensed JRDB dataset")
    parser.add_argument("--manifest",required=True,type=Path,help="Frame list, sequence split, calibrated transforms")
    parser.add_argument("--output",required=True,type=Path,help="New local import JSON file (never overwrite)")
    parser.add_argument("--points-per-frame",type=int,default=6000)
    parser.add_argument("--accept-license",action="store_true",help="Confirm JRDB access/license terms and local data rights")
    args=parser.parse_args(argv)
    if not args.accept_license:
        parser.error("--accept-license must confirm local authorized JRDB use")
    try:
        data=convert(args.root,json.loads(args.manifest.read_text(encoding="utf-8")),args.points_per_frame)
        with args.output.open("x",encoding="utf-8") as f:
            json.dump(data,f,separators=(",",":"),allow_nan=False)
    except (ValueError,KeyError,OSError,TypeError) as exc:
        parser.error(str(exc))
    print(f"Saved {len(data['frames'])} frames to {args.output}; keep output local and respect JRDB's license.")


if __name__ == "__main__":
    main()
