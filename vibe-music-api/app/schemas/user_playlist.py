from typing import Literal

from pydantic import Field

from app.schemas.song import ApiModel


class UserPlaylistCreate(ApiModel):
    title: str = Field(min_length=1, max_length=60)
    introduction: str | None = Field(default=None, max_length=500)
    style: str | None = Field(default=None, max_length=50)
    visibility: Literal["public", "private"] = "public"


class UserPlaylistUpdate(ApiModel):
    title: str | None = Field(default=None, min_length=1, max_length=60)
    introduction: str | None = Field(default=None, max_length=500)
    style: str | None = Field(default=None, max_length=50)
    visibility: Literal["public", "private"] | None = None


class PlaylistTrackAdd(ApiModel):
    song_id: int = Field(gt=0, le=2**63 - 1)


class PlaylistTrackOrder(ApiModel):
    song_ids: list[int] = Field(min_length=1, max_length=500)


class UserPlaylistSummary(ApiModel):
    playlist_id: int
    title: str
    cover_url: str | None
    introduction: str | None
    style: str | None
    visibility: str
    is_official: bool
    song_count: int
