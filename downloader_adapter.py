import uuid
from pathlib import Path


class DownloaderAdapter:
    def download(self, youtube_url, destination):
        raise NotImplementedError("Use lawful downloader for owned content")


class MockDownloader(DownloaderAdapter):
    def download(self, youtube_url, destination):
        destination.mkdir(parents=True, exist_ok=True)
        f = destination / ("mock_" + uuid.uuid4().hex[:8] + ".mp4")
        f.write_bytes(b"")
        return f