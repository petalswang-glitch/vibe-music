from pydantic import Field

from app.schemas.song import ApiModel


class MetadataCandidate(ApiModel):
    source: str
    title: str
    artist: str | None = None
    album: str | None = None
    release_date: str | None = None
    duration_seconds: float | None = None
    cover_url: str | None = None
    genre: str | None = None
    has_synced_lyrics: bool = False
    lyric: str | None = None
    score: int = 0


class LyricCandidate(ApiModel):
    source: str
    title: str
    artist: str | None = None
    album: str | None = None
    duration_seconds: float | None = None
    has_synced_lyrics: bool = False
    lyric: str


class MetadataSearchResult(ApiModel):
    items: list[MetadataCandidate]
    lyrics: list[LyricCandidate]
    warnings: list[str]
    cached: bool = False


class ApplyCoverUrl(ApiModel):
    cover_url: str = Field(min_length=8, max_length=2048)
