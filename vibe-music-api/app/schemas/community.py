from pydantic import Field

from app.schemas.song import ApiModel


class SongComment(ApiModel):
    song_id: int
    content: str = Field(max_length=255)
    parent_id: int | None = None


class PlaylistComment(ApiModel):
    playlist_id: int
    content: str = Field(max_length=255)
    parent_id: int | None = None


class FeedbackInput(ApiModel):
    content: str = Field(min_length=1, max_length=255)
