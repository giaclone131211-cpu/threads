from core.alignment import (
    WordAlignmentService, map_recognized_word_times, map_word_times_to_script,
)


def test_map_word_times_to_exact_vietnamese_script():
    text = "Xin chào Việt Nam!"
    recognized = [
        {"text": "Xin", "start": 0.10, "end": 0.35},
        {"text": " chào", "start": 0.36, "end": 0.72},
        {"text": " Việt", "start": 0.74, "end": 1.05},
        {"text": " Nam!", "start": 1.06, "end": 1.40},
    ]
    result = map_word_times_to_script(text, recognized, 1.5)
    assert [item["text"] for item in result["words"]] == ["Xin", "chào", "Việt", "Nam!"]
    assert result["matched_words"] == 4
    assert result["alignment_ratio"] == 1.0
    assert result["words"][0]["start"] == 0.1
    assert result["words"][-1]["end"] == 1.4
    assert result["warning"] is None


def test_unmatched_word_is_interpolated_and_reported():
    result = map_word_times_to_script(
        "Xin chào bạn nhé",
        [
            {"text": "Xin", "start": 0.0, "end": 0.2},
            {"text": " chào", "start": 0.21, "end": 0.5},
            {"text": " nhé", "start": 0.8, "end": 1.0},
        ],
        1.1,
    )
    assert result["matched_words"] == 3
    assert result["total_words"] == 4
    assert result["words"][2]["matched"] is False
    assert 0.5 <= result["words"][2]["start"] < result["words"][2]["end"] <= 0.8
    assert result["warning"]


def test_service_uses_injected_aligner_without_loading_whisper(tmp_path):
    service = WordAlignmentService(
        tmp_path,
        aligner_fn=lambda audio, text: {
            "words": [{"index": 0, "text": "Xin", "start": 0.0, "end": 0.2, "matched": True}],
            "duration_seconds": 0.2,
            "matched_words": 1,
            "total_words": 1,
            "alignment_ratio": 1.0,
            "warning": None,
        },
    )
    job_id = service.submit(tmp_path / "fake.wav", "Xin")
    import time
    deadline = time.time() + 3
    job = service.get(job_id)
    while time.time() < deadline and job["status"] not in {"completed", "failed"}:
        time.sleep(0.01)
        job = service.get(job_id)
    assert job["status"] == "completed"
    assert job["result"]["words"][0]["text"] == "Xin"
    service.executor.shutdown(wait=True)


def test_map_recognized_word_times_needs_no_script():
    result = map_recognized_word_times(
        [
            {"text": " Xin", "start": 0.1, "end": 0.3},
            {"text": " chào!", "start": 0.31, "end": 0.7},
        ],
        0.8,
    )
    assert [word["text"] for word in result["words"]] == ["Xin", "chào!"]
    assert result["words"][0]["start"] == 0.1
    assert result["total_words"] == 2
    assert result["alignment_method"] == "faster-whisper-asr"
    assert result["warning"] is None


def test_map_recognized_word_times_allows_speechless_audio():
    result = map_recognized_word_times([], 2.5)
    assert result["words"] == []
    assert result["duration_seconds"] == 2.5
    assert result["warning"]


def test_uploaded_alignment_audio_is_deleted_after_background_job(tmp_path):
    audio_path = tmp_path / "uploaded.wav"
    audio_path.write_bytes(b"temporary audio")
    service = WordAlignmentService(
        tmp_path / "models",
        aligner_fn=lambda audio, text: {
            "words": [], "duration_seconds": 1.0, "matched_words": 0,
            "total_words": 0, "alignment_ratio": 0.0, "warning": "no speech",
        },
    )
    job_id = service.submit(audio_path, "", delete_after=True)
    import time
    deadline = time.time() + 3
    job = service.get(job_id)
    while time.time() < deadline and job["status"] not in {"completed", "failed"}:
        time.sleep(0.01)
        job = service.get(job_id)
    assert job["status"] == "completed"
    assert not audio_path.exists()
    service.executor.shutdown(wait=True)
