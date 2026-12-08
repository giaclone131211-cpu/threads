"""Static integration checks for the per-card independent narration workflow."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_segmented_narration_controls_are_present_and_unique():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), "HTML must not contain duplicate element IDs"
    for element_id in (
        "segment-studio", "segment-list", "segments-generate-all",
        "segments-export", "segments-global-status",
    ):
        assert f'id="{element_id}"' in html


def test_every_image_uses_its_own_tts_job_and_alignment():
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "async function generateSegmentSpeech(segment)" in js
    assert "body: JSON.stringify({ text: cleanText, voice, provider:" in js
    assert "segment.jobId = created.job_id" in js
    assert "segment.alignment = await createWordAlignment(segment.jobId, segment.spokenText" in js
    assert "let submittedCount = 0" in js
    assert "const submitted = await Promise.all(narrationSegments.map(async (segment) =>" in js
    assert "const completed = await Promise.all(activeSegments.map(async (segment) =>" in js
    assert "segments-batch-progress" in (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def test_segmented_export_reuses_the_exact_live_preview_assets_and_timeline():
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    export = js.split("async function exportSegmentedVideo()", 1)[1].split("async function convertWebMToMp4", 1)[0]
    assert "const prepared = liveEditorPreview" in export
    assert "const images = prepared.images" in export
    assert "const mediaImages = prepared.mediaImages" in export
    assert "const audioBuffers = prepared.audioBuffers" in export
    assert "const timeline = prepared.timeline" in export
    assert "const AudioContextCtor = window.AudioContext || window.webkitAudioContext" in export
    assert "audioContext = new AudioContextCtor({ latencyHint: 'playback' })" in export
    assert "audioContext = prepared.audioContext" not in export
    assert "audioContext !== liveEditorPreview.audioContext" in js
    assert "source.start(startAt + timeline[index].start)" in export
    assert "images[activeIndex]" in export
    assert "loadEditorImage(" not in export
    assert "fetch(segment.audioUrl" not in export
    assert "createWordAlignment(" not in export
    assert "Đồng hồ âm thanh không tăng trong 3,5 giây" in export
    assert "recordingStartTimer" not in export
    assert "recorder.state !== 'recording'" in export
    assert "const startAt = audioContext.currentTime" in export
    assert "threads-karaoke-theo-anh-" in js


def test_editing_a_script_invalidates_old_wav_and_export_requires_all_cards():
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "segment.status = 'stale'" in js
    assert "segment.inputText !== segment.text.trim()" in js
    start = js.index("  function updateSegmentExportButton()")
    end = js.index("  function updateSegmentCardUi", start)
    contract = js[start:end]
    assert "getIncompleteNarrationSegments()" in contract
    assert "const allReady = narrationSegments.length > 0 && incomplete.length === 0" in contract
    assert "button.disabled = !allReady || !liveEditorPreview.ready" in contract
    assert "Chưa thể dựng video để tránh mất thẻ" in contract
    assert "ảnh chưa có WAV sẽ được bỏ qua" not in contract


def test_karaoke_can_export_from_uploaded_image_audio_pairs_without_script():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    backend = (ROOT / "app.py").read_text(encoding="utf-8")
    for element_id in (
        "karaoke-file-scenes", "karaoke-add-scene", "karaoke-export-files",
        "karaoke-transcribe-files", "karaoke-files-status",
    ):
        assert f'id="{element_id}"' in html
    assert "async function exportKaraokeFromFiles()" in js
    assert "addEventListener('click', exportKaraokeFromFiles)" in js
    assert "createUploadedWordAlignment(input.audioFile, status)" in js
    assert "FormData()" in js
    assert "audioContext.decodeAudioData(audioBytes.slice(0))" in js
    assert "karaoke-tu-chon-${Date.now()}.mp4" in js
    assert "convertWebMToMp4(blob, 'karaoke-tu-chon', outputFrameRate, totalDuration)" in js
    assert '@app.post("/api/tts/alignment-uploads")' in backend
    assert 'alignment_service.submit(audio_path, "", delete_after=True)' in backend
    assert "không cần nhập kịch bản" in html.lower()
    assert "addEventListener('click', exportKaraokeVideo)" not in js
    assert "async function exportKaraokeVideo()" not in js


def test_canvas_karaoke_helpers_are_preserved_for_uploaded_scenes():
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    for helper in (
        "function roundRect(",
        "function wrapText(",
        "function drawKaraokeBackground(",
        "function karaokeActiveWord(",
        "function drawKaraokeCaption(",
        "function waitForMediaMetadata(",
    ):
        assert helper in js, f"Missing Karaoke renderer dependency: {helper}"
    renderer = js.split("function drawSegmentKaraokeFrame(", 1)[1].split("function refreshKaraokeFileControls(", 1)[0]
    assert "segment.displayLabel || segmentLabel(segment)" not in renderer
    assert "ĐANG PHÁT THUYẾT MINH" not in renderer


def test_tts_polling_backoff_and_lazy_audio_controls_reduce_repeat_requests():
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    poll = js.split("async function pollTTSJob(", 1)[1].split("function setKaraokeState", 1)[0]
    assert "Math.min(4000" in poll
    assert "payload.status === 'queued' ? 1800 : 1400" in poll
    assert "audio.preload = 'none'" in js
    assert "ui.audio.load();" not in js


def test_segmented_export_uses_independent_audio_clock_and_stall_watchdog():
    js = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    export = js.split("async function exportSegmentedVideo()", 1)[1].split("async function convertWebMToMp4", 1)[0]
    assert "new AudioContextCtor({ latencyHint: 'playback' })" in export
    assert "recordingStartTimer" not in export
    assert "recorder.state !== 'recording'" in export
    assert "const startAt = audioContext.currentTime" in export
    assert "audioContext.state !== 'running'" in export
    assert "lastClockAdvanceAt" in export
    assert "Đồng hồ âm thanh không tăng trong 3,5 giây" in export
