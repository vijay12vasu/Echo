import pytest
from tools.ui_audit.ui_contract import check_chat_contract, check_island_contract, check_separation_contract

def test_chat_contract_perfect_match():
    native = {
        "client_rect": {"width": 390, "height": 300},
        "layered": True
    }
    dom = {
        "dpr": 1.0,
        "surface_rect": {"width": 390, "height": 298},
        "styles": {"body_bg": "rgba(0, 0, 0, 0)"}
    }
    issues = check_chat_contract(native, dom)
    assert len(issues) == 0, f"Expected 0 issues, got {issues}"

def test_chat_contract_excess_space():
    native = {
        "client_rect": {"width": 390, "height": 500},
        "layered": True
    }
    dom = {
        "dpr": 1.0,
        "surface_rect": {"width": 390, "height": 150},
        "styles": {"body_bg": "rgba(0, 0, 0, 0)"}
    }
    issues = check_chat_contract(native, dom)
    assert any(i["code"] == "CHAT_EXCESS_EMPTY_SPACE" for i in issues)

def test_island_contract_pill_shape():
    native = {
        "client_rect": {"width": 200, "height": 52},
        "layered": True
    }
    dom = {
        "dpr": 1.0,
        "surface_rect": {"width": 200, "height": 52},
        "styles": {"body_bg": "rgba(0, 0, 0, 0)"}
    }
    issues = check_island_contract(native, dom)
    assert len(issues) == 0

def test_island_contract_black_surface_failure():
    native = {
        "client_rect": {"width": 200, "height": 52},
        "layered": False  # Missing layered style
    }
    dom = {
        "dpr": 1.0,
        "surface_rect": {"width": 200, "height": 52},
        "styles": {"body_bg": "rgba(0, 0, 0, 0)"}
    }
    issues = check_island_contract(native, dom)
    assert any(i["code"] == "BLACK_SURFACE_SUSPECTED" for i in issues)

def test_separation_contract_coupled():
    chat = {"rect": {"x": 100, "y": 105, "width": 390, "height": 300}}
    island = {"rect": {"x": 100, "y": 50, "width": 200, "height": 52}}
    # Island bottom is 102. Chat Y is 105. Difference is 3 (<=5).
    issues = check_separation_contract(chat, island)
    assert any(i["code"] == "CHAT_AND_DOCK_COUPLED" for i in issues)

def test_separation_contract_decoupled():
    chat = {"rect": {"x": 100, "y": 300, "width": 390, "height": 300}}
    island = {"rect": {"x": 100, "y": 50, "width": 200, "height": 52}}
    issues = check_separation_contract(chat, island)
    assert len(issues) == 0
