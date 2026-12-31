from datetime import date
from typing import Literal

from app.schemas.song import ApiModel, SongView

SearchType = Literal["all", "song", "artist", "album", "playlist"]
SearchSort = Literal["relevance", "pure", "hot", "latest"]


class SearchArtistView(ApiModel):
    artist_id: int
    artist_name: str
    avatar: str | None = None
    area: str | None = None


class SearchAlbumView(ApiModel):
    album_id: int
    title: str
    artist_id: int | None = None
    artist_name: str | None = None
    cover_url: str | None = None
    release_date: date | None = None


class SearchPlaylistView(ApiModel):
    playlist_id: int
    title: str
    cover_url: str | None = None
    style: str | None = None


class SearchSongView(SongView):
    matched_lyric: str | None = None


class SearchSongSection(ApiModel):
    total: int
    items: list[SearchSongView]


class SearchArtistSection(ApiModel):
    total: int
    items: list[SearchArtistView]


class SearchAlbumSection(ApiModel):
    total: int
    items: list[SearchAlbumView]


class SearchPlaylistSection(ApiModel):
    total: int
    items: list[SearchPlaylistView]


class UnifiedSearchResponse(ApiModel):
    query: str
    type: SearchType
    sort: SearchSort
    songs: SearchSongSection
    artists: SearchArtistSection
    albums: SearchAlbumSection
    playlists: SearchPlaylistSection


class SuggestItem(ApiModel):
    kind: Literal["song", "artist", "album", "playlist"]
    id: int
    label: str
    subtitle: str | None = None
    cover_url: str | None = None


class SuggestResponse(ApiModel):
    query: str
    items: list[SuggestItem]


class HotSearchItem(ApiModel):
    keyword: str
    source: Literal["query", "chart", "artist"]


class HotSearchResponse(ApiModel):
    items: list[HotSearchItem]
