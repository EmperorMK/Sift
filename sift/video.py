"""Turn a video into a handful of frames the vision path can read.

The model can't watch video, but it can look at images. ffmpeg is used when it
is on PATH, or via the imageio-ffmpeg wheel (which ships a binary).
"""
import os
import subprocess
import tempfile


def ffmpeg_bin():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - fall back to whatever is on PATH
        return "ffmpeg"


def frames(data, count=4):
    """Return [jpeg bytes] sampled across the video. Raises when ffmpeg fails."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "in.mp4")
        with open(path, "wb") as f:
            f.write(data)
        pattern = os.path.join(d, "f%02d.jpg")
        subprocess.run(
            [ffmpeg_bin(), "-y", "-i", path, "-vf", "thumbnail=100,scale=640:-1",
             "-frames:v", str(count), pattern],
            capture_output=True, timeout=180, check=True)
        out = []
        for name in sorted(os.listdir(d)):
            if name.startswith("f") and name.endswith(".jpg"):
                with open(os.path.join(d, name), "rb") as f:
                    out.append(f.read())
        return out
