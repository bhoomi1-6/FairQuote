"""DVLA and document -> candidate intake fields. The sample text below is synthetic: it
shows what the mapper accepts, not how LandingAI actually lays out a real licence or V5C."""
from datetime import date

from src.intake.mapping import document_to_fields, dvla_to_fields

TODAY = date(2026, 11, 3)


def test_dvla_record_maps_to_vehicle_fields():
    body = {"registration": "AA01AAA", "make": "Toyota", "model": "Yaris", "year": 2018, "insuranceGrade": 6}
    assert dvla_to_fields(body) == {"year": 2018, "insurance_grade": 6}      # the mock has no engine size
    assert dvla_to_fields({**body, "engineSize": 1.5})["engine_size"] == 1.5


def test_licence_style_text():
    md = "Surname: SMITH\nDate of birth: 03.07.1985\nAddress: 12 High Street, Reading, RG1 2AB\n"
    assert document_to_fields({"markdown": md}, TODAY) == {"age": 41, "postcode": "RG1 2AB"}


def test_age_is_exact_around_the_birthday():
    before = document_to_fields({"markdown": "Date of birth: 04/11/2000"}, TODAY)
    on = document_to_fields({"markdown": "Date of birth: 03/11/2000"}, TODAY)
    assert before["age"] == 25 and on["age"] == 26


def test_v5c_style_table():
    md = ("| Field | Value |\n|---|---|\n| Date of first registration | 14/03/2018 |\n"
          "| Cylinder capacity (cc) | 1598 cc |\n")
    assert document_to_fields({"markdown": md}, TODAY) == {"year": 2018, "engine_size": 1.6}


def test_named_month_dates():
    assert document_to_fields({"markdown": "Date of birth: 3 July 1985"}, TODAY)["age"] == 41


def test_conflicting_or_ambiguous_values_are_skipped_not_guessed():
    md = ("Date of birth: 03.07.1985\nDate of birth: 04.08.1990\n"
          "Address: 1 A Road, RG1 2AB\nAddress: 2 B Road, M1 1AA\n")
    assert document_to_fields({"markdown": md}, TODAY) == {}


def test_future_birth_date_is_ignored():
    assert document_to_fields({"markdown": "Date of birth: 01/01/2030"}, TODAY) == {}


def test_nothing_reliable_gives_nothing():
    assert document_to_fields({"markdown": "Some letter\nDear customer, please pay."}, TODAY) == {}
    assert document_to_fields({}, TODAY) == {} and document_to_fields({"markdown": 5}, TODAY) == {}
    assert document_to_fields("not a dict", TODAY) == {}


def test_numbered_uk_photocard_licence_fields():
    md = ("DRIVING LICENCE\n1. SMITH\n2. JOHN\n3. 03.07.1985 UK\n4a. 01.01.2020\n"
          "8. 12 HIGH STREET, READING RG1 2AB\n")
    assert document_to_fields({"markdown": md}, TODAY) == {"age": 41, "postcode": "RG1 2AB"}


def test_numbered_lines_mean_nothing_without_a_licence_heading():
    md = "Steps\n3. 03.07.1985 is when it happened\n8. Go to RG1 2AB\n"
    assert document_to_fields({"markdown": md}, TODAY) == {}
