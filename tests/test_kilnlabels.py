import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from geomkin.kilnlabels import haversine_m, parse_label, parse_tile_name, pixel_to_latlon  # noqa: E402


def test_tile_name_variants():
    assert parse_tile_name("20.1249_72.7295.png") == (20.1249, 72.7295)
    assert parse_tile_name("dataset/train/images/28.61,77.20.png") == (28.61, 77.20)
    with pytest.raises(ValueError):
        parse_tile_name("tile_0001.png")


@pytest.mark.parametrize("entry", [
    "FCBK 10 20 30 20 30 40 10 40",                       # YOLO-OBB pixels, space
    "FCBK,10,20,30,20,30,40,10,40",                       # comma separated
    "10 20 30 20 30 40 10 40 FCBK 0",                     # DOTA
    ["FCBK", "10", "20", "30", "20", "30", "40", "10", "40"],
    "1 0.078125 0.15625 0.234375 0.15625 0.234375 0.3125 0.078125 0.3125",  # numeric id, normalised
])
def test_parse_label_formats(entry):
    obb = parse_label(entry)
    assert obb.cls == "FCBK" and obb.cls_id == 1
    assert obb.centroid == pytest.approx((20, 30))
    assert obb.to_yolo_obb_line().startswith("1 0.078125 0.156250")


def test_zigzag_case_insensitive():
    assert parse_label("zigzag 1 1 2 1 2 2 1 2").cls == "Zigzag"


def test_pixel_to_latlon_center_is_identity_and_scale():
    lat, lon = pixel_to_latlon(64, 64, 25.0, 80.0)
    assert (lat, lon) == pytest.approx((25.0, 80.0))
    lat2, lon2 = pixel_to_latlon(128, 64, 25.0, 80.0, geometry="flat10")  # 64 px east = 640 m
    assert haversine_m(lat, lon, lat2, lon2) == pytest.approx(640, rel=0.01)
    lat4, lon4 = pixel_to_latlon(64, 0, 25.0, 80.0)          # degree pixels: 64 px north ~ 644 m
    assert haversine_m(lat, lon, lat4, lon4) == pytest.approx(644.4, rel=0.01)
    lat5, lon5 = pixel_to_latlon(128, 64, 25.0, 80.0)        # 64 px east ~ 644 * cos(25) = 584 m
    assert haversine_m(lat, lon, lat5, lon5) == pytest.approx(644.4 * 0.9063, rel=0.01)
    lat3, _ = pixel_to_latlon(64, 0, 25.0, 80.0)        # 64 px up = 640 m north
    assert lat3 > lat
