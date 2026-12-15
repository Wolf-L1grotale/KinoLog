"""Golden vectors for the Enpass-style logical checksum.

The value must stay byte-for-byte compatible with the mobile
`ContentHash.kt`; otherwise desktop and phone would keep re-uploading the
same vault forever.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sync import content_hash

ROWS = [
    {
        "tmdb_id": 603,
        "imdb_id": "tt0133093",
        "title": "The Matrix",
        "original_title": "The Matrix",
        "media_type": "movie",
        "poster_path": "/p.jpg",
        "backdrop_path": "/b.jpg",
        "overview": "Neo",
        "release_date": "1999-03-31",
        "vote_average": 8.2,
        "current_status": "completed",
        "current_season": 0,
        "current_episode": 0,
        "total_seasons": 0,
        "total_episodes": 0,
        "notes": None,
        "personal_rating": 9.0,
        "hlc_time": 1700000000000,
        "hlc_counter": 0,
        "device_id": "abc123",
        "deleted_at": None,
    },
    {
        "tmdb_id": 1399,
        "imdb_id": None,
        "title": "Game of Thrones",
        "original_title": "Game of Thrones",
        "media_type": "tv",
        "poster_path": None,
        "backdrop_path": None,
        "overview": None,
        "release_date": "2011-04-17",
        "vote_average": 8.4,
        "current_status": "watching",
        "current_season": 2,
        "current_episode": 5,
        "total_seasons": 8,
        "total_episodes": 73,
        "notes": "",
        "personal_rating": None,
        "hlc_time": 1700000001000,
        "hlc_counter": 3,
        "device_id": "abc123",
        "deleted_at": "2024-01-01T00:00:00.000",
    },
]

EXPECTED = "d0512d61a7be10fc7ea7ea0e6c7559aa"


def test_content_hash_golden_vector():
    assert content_hash(ROWS) == EXPECTED


if __name__ == "__main__":
    actual = content_hash(ROWS)
    print(f"content_hash = {actual}")
    assert actual == EXPECTED, f"expected {EXPECTED}, got {actual}"
    print("golden vector OK")
