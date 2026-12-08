from core.image_ocr import clean_ocr_lines, read_image_text_from_data_uri


def test_ocr_keeps_chat_bubbles_in_reading_order_and_filters_ui_chrome():
    lines = [
        (10, 8, "beponviii 9 giờ", 0.99),
        (70, 50, "mấy khi có dịp", 0.98),
        (100, 50, "00:10", 0.99),
        (175, 140, "đó ngày này có dc nghĩ đâu", 0.97),
        (250, 50, "tht má", 0.96),
        (330, 50, "là hồi đó mình vô văn hoá", 0.98),
        (410, 50, "giờ tụi nó có văn hoá", 0.98),
        (455, 200, "😂 5 😂", 0.99),
    ]
    text = clean_ocr_lines(lines, source_text="trích lời bạn t nói")
    assert text.splitlines() == [
        "mấy khi có dịp",
        "đó ngày này có dc nghĩ đâu",
        "tht má",
        "là hồi đó mình vô văn hoá",
        "giờ tụi nó có văn hoá",
    ]


def test_ocr_deduplicates_and_ignores_low_confidence():
    lines = [
        (10, 10, "Một câu trong ảnh", 0.95),
        (14, 12, "Một câu trong ảnh", 0.92),
        (60, 10, "Một dòng quá mờ", 0.20),
    ]
    assert clean_ocr_lines(lines) == "Một câu trong ảnh"


def test_ocr_does_not_upload_or_crash_on_invalid_image_data():
    result = read_image_text_from_data_uri("data:image/png;base64,not-a-valid-image")
    assert result["status"] in {"invalid_image", "failed"}
    assert result["text"] == ""


def test_ppocrv6_uses_multilingual_model_route_for_vietnamese(monkeypatch):
    import sys
    import types
    from core import image_ocr

    captured = {}

    class FakeRapidOCR:
        def __init__(self, *, params):
            captured.update(params)

    fake_module = types.ModuleType("rapidocr")
    fake_module.RapidOCR = FakeRapidOCR
    monkeypatch.setitem(sys.modules, "rapidocr", fake_module)
    image_ocr.reset_ocr_engine_for_tests()
    try:
        image_ocr._load_engine()
        assert captured["Det.lang_type"] == "multi"
        assert captured["Rec.lang_type"] == "multi"
        assert captured["Det.ocr_version"] == "PP-OCRv6"
        assert captured["Rec.ocr_version"] == "PP-OCRv6"
    finally:
        image_ocr.reset_ocr_engine_for_tests()


def test_ocr_preserves_same_sentence_repeated_in_separate_chat_bubbles():
    lines = [
        (40, 20, "Ok nha", 0.97),
        (180, 20, "Ok nha", 0.96),
    ]
    assert clean_ocr_lines(lines).splitlines() == ["Ok nha", "Ok nha"]
