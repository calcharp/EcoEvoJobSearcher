from jobboards.geo.normalize import (
    fix_mojibake,
    is_generic_institution,
    normalize_name,
    parse_location,
    resolution_input_key,
)


def test_mojibake_sao_paulo():
    assert "sao" in normalize_name(fix_mojibake("University of SÃ£o Paulo"))


def test_wurzburg_variants_share_key():
    a = normalize_name("University of Würzburg")
    b = normalize_name("University of Wuerzburg")
    c = normalize_name(fix_mojibake("University of WÃ¼rzburg"))
    assert a == b == c


def test_generic_job_token():
    assert is_generic_institution("Job")
    assert is_generic_institution("University")
    assert not is_generic_institution("Cornell University")


def test_parse_location_coarse_state():
    loc = parse_location("California")
    assert loc["too_coarse"] is True
    assert loc["city"] is None


def test_parse_location_city_state():
    loc = parse_location("Seattle, WA")
    assert loc["city"] == "Seattle"
    assert loc["country_code"] == "us"
    assert loc["too_coarse"] is False


def test_parse_remote():
    loc = parse_location("Remote")
    assert loc["is_remote"] is True


def test_resolution_key_stable_for_formatting():
    k1 = resolution_input_key("Cornell University", "Ithaca, New York (US)")
    k2 = resolution_input_key("Cornell  University", "Ithaca, NY")
    assert k1 == k2
