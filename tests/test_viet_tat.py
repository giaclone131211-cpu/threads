"""Chuẩn hóa chữ viết tắt trước khi đưa vào giọng đọc."""
import json

import pytest

from core import viet_tat
from core.viet_tat import normalize_for_speech


def spoken(text, rules=None):
    return normalize_for_speech(text, rules=rules)[0]


@pytest.mark.parametrize("raw, expected", [
    ("koo quá rồi", "không quá rồi"),
    ("ko biết", "không biết"),
    ("k0 biết", "không biết"),
    ("Ko biết", "không biết"),
    ("hok biết", "không biết"),
    ("k biết", "không biết"),
    ("SDDT: 0901234567", "số điện thoại: 0901234567"),
    ("sđt mình đây, sdt khác", "số điện thoại mình đây, số điện thoại khác"),
    ("SĐT", "số điện thoại"),
    ("dc rồi", "được rồi"),
    ("đc rồi", "được rồi"),
    ("mn ơi", "mọi người ơi"),
    ("đi vs mình", "đi với mình"),
    ("cứ ib hoặc rep nhé", "cứ nhắn tin riêng hoặc trả lời nhé"),
    ("tks bạn, thanks nha", "cảm ơn bạn, cảm ơn nha"),
])
def test_default_abbreviations(raw, expected):
    assert spoken(raw) == expected


@pytest.mark.parametrize("raw", ["ck mình đi vắng", "vk ơi", "bn tuổi", "m đi đâu", "t đi học"])
def test_ambiguous_words_stay_by_default(raw):
    assert spoken(raw) == raw


@pytest.mark.parametrize("raw", [
    "Được rồi, đã xong", "đức", "adc", "mnk", "kofi", "ok",
    "20/11/2026 lúc 7h30, 1tr5, 16 độ, TP.HCM, THPT, CCCD",
    "1000 và 0000", "10m và 5M", "2,1M lượt",
])
def test_does_not_touch_other_words_numbers_or_dates(raw):
    assert spoken(raw) == raw


def test_stretched_letters_collapse_but_keep_diacritics():
    assert spoken("quááááá") == "quá"
    assert spoken("đẹppppp") == "đẹp"
    assert spoken("wowwww") == "wow"
    assert spoken("hay quá nè") == "hay quá nè"  # hai chữ lặp thì giữ nguyên


def test_laughter_is_not_turned_into_khong():
    assert spoken("kkkk") == "kkkk"
    assert spoken("kkk hay quá") == "kkk hay quá"


@pytest.mark.parametrize("raw, expected", [
    ("giá 50k", "giá 50000"),
    ("2,1K lượt thích", "2100 lượt thích"),
    ("1.2k", "1200"),
    ("tặng 5K nè", "tặng 5000 nè"),
])
def test_number_plus_k(raw, expected):
    assert spoken(raw) == expected


def test_disabled_rule_is_ignored_and_enabled_custom_rule_applies():
    rules = [
        {"pattern": "ck", "read": "chồng", "enabled": False},
        {"pattern": "bn", "read": "bao nhiêu", "enabled": True},
    ]
    assert spoken("ck bn tuổi", rules=rules) == "ck bao nhiêu tuổi"


def test_invalid_regex_rule_is_skipped_with_warning():
    rules = [{"pattern": "(", "read": "x", "enabled": True},
             {"pattern": "mn", "read": "mọi người", "enabled": True}]
    text, warning = normalize_for_speech("mn ơi", rules=rules)
    assert text == "mọi người ơi"
    assert warning and "(" in warning


def test_load_rules_from_file_and_fallback(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"rules": [{"pattern": "zz", "read": "ê", "enabled": True}]}), encoding="utf-8")
    rules, warning = viet_tat.load_rules(good)
    assert warning is None and rules == [{"pattern": "zz", "read": "ê", "enabled": True}]

    broken = tmp_path / "broken.json"
    broken.write_text("{không phải json", encoding="utf-8")
    rules, warning = viet_tat.load_rules(broken)
    assert rules == viet_tat.DEFAULT_RULES and warning

    rules, warning = viet_tat.load_rules(tmp_path / "missing.json")
    assert rules == viet_tat.DEFAULT_RULES and warning


def test_shipped_json_matches_defaults():
    rules, warning = viet_tat.load_rules(viet_tat.RULES_PATH)
    assert warning is None
    assert rules == viet_tat.DEFAULT_RULES


def test_never_changes_empty_or_plain_text():
    assert spoken("") == ""
    assert spoken("Hôm nay trời đẹp quá.") == "Hôm nay trời đẹp quá."


@pytest.mark.parametrize("raw", ["K-pop hay quá", "mình thích k-pop", "ko-ko", "đi dc-3"])
def test_hyphenated_words_are_not_abbreviations(raw):
    assert spoken(raw) == raw


def test_full_social_dictionary_is_valid_and_loaded_without_fallback():
    rules, warning = viet_tat.load_rules(viet_tat.RULES_PATH)
    assert warning is None
    assert len(rules) >= 160
    assert all(rule["read"].strip() for rule in rules)
    assert spoken("nyc rep cmt và cfs") == "người yêu cũ trả lời bình luận và tâm sự ẩn danh"
    assert spoken("kbt chx, thui đi ngủ") == "không biết chưa, thôi đi ngủ"
    assert spoken("ATSM, AHBP, hppd, mn flex quá slay") == (
        "ảo tưởng sức mạnh, anh hùng bàn phím, chúc mừng sinh nhật, "
        "mọi người khoe quá rất xuất sắc"
    )


def test_large_dictionary_spells_out_vietnamese_slang_and_accepts_more_than_200_rules():
    rules, warning = viet_tat.load_rules(viet_tat.RULES_PATH)
    assert warning is None
    assert len(rules) == 774
    assert viet_tat.MAX_RULES >= len(rules)
    assert spoken("dcm, vkl, vl, đcm và v k l", rules=rules) == (
        "đờ cờ mờ, vờ vờ lờ, vờ lờ, đờ cờ mờ và vờ vờ lờ"
    )


def test_rule_cap_is_exactly_1000_and_rejects_1001():
    assert viet_tat.MAX_RULES == 1000
    rules = [{"pattern": f"zz{i}", "read": "z", "enabled": True} for i in range(1001)]
    with pytest.raises(ValueError, match="1000"):
        viet_tat.validate_rules(rules)
