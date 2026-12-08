"""MP4 conversion endpoint tests using a tiny generated WebM fixture."""
import shutil
import subprocess

import pytest

pytest.importorskip("flask")
imageio_ffmpeg = pytest.importorskip("imageio_ffmpeg")
from app import create_app


def _first_decoded_pts(ffmpeg, media_path, media_kind):
    command = [ffmpeg, "-hide_banner", "-loglevel", "info", "-copyts", "-i", str(media_path),
               "-map", f"0:{media_kind}:0"]
    if media_kind == "v":
        command += ["-vf", "showinfo", "-an", "-frames:v", "1", "-f", "null", "-"]
    else:
        command += ["-af", "ashowinfo", "-vn", "-frames:a", "1", "-f", "null", "-"]
    probe = subprocess.run(command, capture_output=True, text=True, timeout=60)
    matches = __import__("re").findall(r"pts_time:([+-]?(?:\d+(?:\.\d*)?|\.\d+))", probe.stderr or "")
    assert matches, probe.stderr
    return float(matches[0])


def test_convert_mp4_preserves_relative_av_timestamp_offset(tmp_path):
    """FFmpeg must retain a deliberate 0.5 s audio lead/lag through conversion."""
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    source = tmp_path / "audio-delayed.webm"
    command = [ffmpeg, "-y", "-hide_banner",
               "-f", "lavfi", "-i", "color=c=blue:s=180x320:r=30:d=2",
               "-itsoffset", "0.5", "-f", "lavfi", "-i", "sine=frequency=500:duration=1.5",
               "-c:v", "libvpx", "-deadline", "realtime", "-c:a", "libopus", "-shortest", str(source)]
    made = subprocess.run(command, capture_output=True, timeout=60)
    if made.returncode:
        pytest.skip("FFmpeg build lacks WebM test encoders")
    source_offset = (_first_decoded_pts(ffmpeg, source, "a")
                     - _first_decoded_pts(ffmpeg, source, "v"))

    app = create_app({"TESTING": True, "APP_SETTINGS_PATH": tmp_path / "settings.json",
                      "ENV_FILE_PATH": tmp_path / ".env"})
    try:
        with app.test_client() as client:
            with source.open("rb") as stream:
                response = client.post("/api/video/convert-mp4",
                                       data={"file": (stream, "audio-delayed.webm"), "fps": "30", "duration": "2"},
                                       content_type="multipart/form-data")
            assert response.status_code == 200, response.get_json()
            target = tmp_path / "preserved-offset.mp4"
            target.write_bytes(response.data)
            output_offset = (_first_decoded_pts(ffmpeg, target, "a")
                             - _first_decoded_pts(ffmpeg, target, "v"))
            # AAC priming introduces approximately 21 ms; allow one frame plus codec delay.
            assert abs(output_offset - source_offset) <= 0.055
            assert response.headers.get("X-Video-AV-Offset-Source") is not None
            assert response.headers.get("X-Video-AV-Offset-Output") is not None
    finally:
        app.extensions["job_manager"].executor.shutdown(wait=True)
        app.extensions["vieneu_tts"]._executor.shutdown(wait=True)
        app.extensions["word_alignment"]._executor.shutdown(wait=True)


def test_convert_mp4_returns_h264_aac_file(tmp_path):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    source = tmp_path / "tiny.webm"
    command = [ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=black:s=180x320:r=12:d=0.5",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5", "-c:v", "libvpx",
               "-deadline", "realtime", "-c:a", "libopus", "-shortest", str(source)]
    made = subprocess.run(command, capture_output=True, timeout=60)
    if made.returncode:
        pytest.skip("FFmpeg build lacks WebM test encoders")
    app = create_app({"TESTING": True, "APP_SETTINGS_PATH": tmp_path / "settings.json",
                      "ENV_FILE_PATH": tmp_path / ".env"})
    try:
        with app.test_client() as client:
            with source.open("rb") as stream:
                response = client.post("/api/video/convert-mp4", data={"file": (stream, "tiny.webm"), "fps": "30"},
                                       content_type="multipart/form-data")
            assert response.status_code == 200
            assert response.mimetype == "video/mp4"
            assert response.headers.get("X-Video-FPS") == "30"
            assert int(response.headers.get("X-Video-Frame-Count", "0")) >= 12
            assert response.data[:8][4:8] == b"ftyp"
            target = tmp_path / "out.mp4"
            target.write_bytes(response.data)
            probe = subprocess.run([ffmpeg, "-i", str(target)], capture_output=True, text=True, timeout=30)
            info = probe.stderr.lower()
            assert "h264" in info
            assert "aac" in info
    finally:
        app.extensions["job_manager"].executor.shutdown(wait=True)
        app.extensions["vieneu_tts"]._executor.shutdown(wait=True)
        app.extensions["word_alignment"]._executor.shutdown(wait=True)


def test_convert_mp4_trims_video_and_audio_to_preview_duration(tmp_path):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    source = tmp_path / "longer-preview.webm"
    command = [ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=blue:s=180x320:r=30:d=0.8",
               "-f", "lavfi", "-i", "sine=frequency=500:duration=0.8", "-c:v", "libvpx",
               "-deadline", "realtime", "-c:a", "libopus", "-shortest", str(source)]
    made = subprocess.run(command, capture_output=True, timeout=60)
    if made.returncode:
        pytest.skip("FFmpeg build lacks WebM test encoders")
    app = create_app({"TESTING": True, "APP_SETTINGS_PATH": tmp_path / "settings.json",
                      "ENV_FILE_PATH": tmp_path / ".env"})
    try:
        with app.test_client() as client:
            with source.open("rb") as stream:
                response = client.post(
                    "/api/video/convert-mp4",
                    data={"file": (stream, "preview.webm"), "fps": "30", "duration": "0.35"},
                    content_type="multipart/form-data",
                )
            assert response.status_code == 200, response.get_json()
            output_duration = float(response.headers["X-Video-Duration"])
            assert abs(output_duration - 0.35) <= 0.12
            assert int(response.headers["X-Video-Frame-Count"]) >= 10
            assert response.mimetype == "video/mp4"
            assert response.data[:8][4:8] == b"ftyp"
    finally:
        app.extensions["job_manager"].executor.shutdown(wait=True)
        app.extensions["vieneu_tts"]._executor.shutdown(wait=True)
        app.extensions["word_alignment"]._executor.shutdown(wait=True)
