"""Tests for city normalization and validation service."""

from __future__ import annotations

import pytest

from kamudan.services.city_service import CityService


@pytest.fixture
def city_service() -> CityService:
    return CityService()


def test_all_provinces_count(city_service: CityService):
    """City service must load all 81 provinces."""
    assert len(city_service.all_provinces) == 81
    assert "ANKARA" in city_service.all_provinces
    assert "İSTANBUL" in city_service.all_provinces
    assert "İZMİR" in city_service.all_provinces


def test_parse_tumu(city_service: CityService):
    """Entering 'Tümü' or variations must return all 81 provinces and is_all=True."""
    valid, invalid, is_all = city_service.parse_and_validate("Tümü")
    assert is_all is True
    assert len(valid) == 81
    assert not invalid

    valid2, invalid2, is_all2 = city_service.parse_and_validate("tumu")
    assert is_all2 is True
    assert len(valid2) == 81
    assert not invalid2


def test_parse_valid_cities_with_turkish_characters(city_service: CityService):
    """City service must normalize Turkish casing properly."""
    input_str = "istanbul, ankara, izmir, diyarbakır, eskişehir"
    valid, invalid, is_all = city_service.parse_and_validate(input_str)
    assert not invalid
    assert is_all is False
    assert valid == ["İSTANBUL", "ANKARA", "İZMİR", "DİYARBAKIR", "ESKİŞEHİR"]


def test_parse_invalid_cities(city_service: CityService):
    """Unknown or invalid city names must be returned in invalid list."""
    input_str = "Ankara, Atlantis, Berlin, İzmir"
    valid, invalid, is_all = city_service.parse_and_validate(input_str)
    assert valid == ["ANKARA", "İZMİR"]
    assert "Atlantis" in invalid
    assert "Berlin" in invalid
    assert is_all is False
