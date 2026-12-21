"""Tests for recorder picture-search coordinates."""

import pytest

from custom_components.hikvision_next.explorer import picture_search_rect


def test_picture_search_rect_converts_panel_coordinates():
    assert picture_search_rect({"x": 100, "y": 200, "width": 300, "height": 400}, recorded=True) == {
        "x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4}


def test_picture_search_rect_preserves_recorder_coordinates():
    rect = {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4}
    assert picture_search_rect(rect) == rect


def test_picture_search_rect_uses_empty_whole_image():
    empty = {"x": 0, "y": 0, "width": 0, "height": 0}
    assert picture_search_rect(None) == empty
    assert picture_search_rect(empty) == empty
    assert picture_search_rect({"x": 0, "y": 0, "width": 1000, "height": 1000}, recorded=True) == empty


def test_picture_search_rect_rejects_out_of_bounds():
    with pytest.raises(ValueError):
        picture_search_rect({"x": 0.8, "y": 0, "width": 0.5, "height": 0.5})
