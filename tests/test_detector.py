import pytest

from drone_agent.perception.detector import detect, parse_query_terms


def one(desc):
    dets = detect(desc)
    assert len(dets) == 1, dets
    return dets[0]


def test_blue_ford_f150_parsed():
    d = one("Blue Ford F150 pickup truck entering through main gate")
    assert (d.object_type, d.subtype, d.color, d.make, d.model, d.action) == \
        ("vehicle", "truck", "blue", "Ford", "F150", "entering")
    assert d.label == "Blue Ford F150"
    assert d.entity_key == "vehicle:blue:ford:f150"


@pytest.mark.parametrize("desc", ["Blue Ford F-150 parked at garage", "blue ford f150 parked at garage"])
def test_model_name_normalised_for_reidentification(desc):
    assert one(desc).entity_key == "vehicle:blue:ford:f150"


def test_generic_vehicle_without_make():
    d = one("Black SUV with no plates parked outside main gate")
    assert (d.subtype, d.color, d.action) == ("suv", "black", "parked")
    assert "no plates" in d.suspicious


def test_person_with_clothing_and_loitering():
    d = one("Person in dark hoodie loitering near main gate")
    assert (d.object_type, d.clothing, d.action) == ("person", "dark hoodie", "loitering")
    assert d.label == "Person in dark hoodie"


def test_clothing_colour_is_not_a_vehicle_colour():
    dets = detect("Blue Ford F150 parked in driveway, man in orange vest unloading tools")
    by_type = {d.object_type: d for d in dets}
    assert by_type["vehicle"].color == "blue"
    assert by_type["person"].clothing == "orange vest"


def test_multiple_objects_in_one_clause():
    types = sorted(d.object_type for d in detect("Delivery person in brown uniform dropping a package at front door"))
    assert types == ["package", "person"]


def test_climbing_is_suspicious():
    d = one("Person climbing the perimeter fence")
    assert d.action == "climbing" and "climbing" in d.suspicious


@pytest.mark.parametrize("desc", ["Main gate closed, no activity, street lights on", "Empty back yard, motion light off",
                                  "Driveway quiet, no activity", ""])
def test_empty_scenes_produce_no_detections(desc):
    assert detect(desc) == []


def test_hedged_description_has_low_confidence():
    assert one("Blurry frame, possibly a person near garage").confidence < 0.6


def test_group_of_people_counted():
    d = one("Two people walking along the perimeter fence")
    assert d.count == 2 and d.label == "Group of 2 people"


def test_fire_is_a_hazard():
    assert any(d.object_type == "hazard" and d.subtype == "fire" for d in detect("Fire near the garage"))


@pytest.mark.parametrize("term,expected", [
    ("truck", {"object_type": "vehicle", "subtype": "truck"}),
    ("trucks", {"object_type": "vehicle", "subtype": "truck"}),
    ("people", {"object_type": "person"}),
    ("vehicles", {"object_type": "vehicle"}),
    ("blue ford", {"object_type": "vehicle", "color": "blue", "make": "Ford"}),
    ("dog", {"object_type": "animal", "subtype": "dog"}),
    ("hoodie", {}),
])
def test_query_terms(term, expected):
    assert parse_query_terms(term) == expected
