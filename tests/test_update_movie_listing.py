import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts.update_movie_listing as listing


class MovieListingTests(unittest.TestCase):
    def test_central_ticket_extracts_poster_and_showtime(self):
        source = (
            'events:[{id:"11504",eventURL:null,href:"/event/11504",'
            'title:"Cineclub Farus - Doble Función",venue:"Paradiso Cultural",'
            'dateParts:{day:"23",monthShort:"Dic",year:"2026",'
            'fullLabel:"miércoles 23 de diciembre de 2026"},'
            'dateLabel:"Mié 23 dic · 20:00",'
            'image:"https://images.example/poster.jpeg",categoryId:"7"}]'
        )

        result = listing.parse_central_ticket(source)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["cinema"], "C.C Cinema paradiso")
        self.assertEqual(result[0]["image"], "https://images.example/poster.jpeg")
        self.assertEqual(
            result[0]["screenings"][0]["start_at"],
            "2026-12-23T20:00:00-03:00",
        )

    def test_empire_extracts_functions_and_cover_image(self):
        response = {
            "espectaculos": {
                "101": {
                    "titulo": "Película de prueba",
                    "url": "/evento/101-pelicula",
                    "imagen_ficha": "img.alternativateatral.com/scripts/es/poster.jpg",
                    "clasificaciones": {"1": {"descripcion": "Cine"}},
                    "lugares": {
                        "1": {
                            "funciones": {
                                "501": {
                                    "proxima_fecha": "2026-12-22 20:30:00",
                                    "dia": "martes",
                                    "hora": "20:30",
                                }
                            }
                        }
                    },
                }
            }
        }
        response["espectaculos"]["102"] = {
            "titulo": "Pieza teatral",
            "clasificaciones": {"1": {"descripcion": "Teatro"}},
            "lugares": response["espectaculos"]["101"]["lugares"],
        }

        result = listing.parse_empire(
            "movieListingCallback(\ufeff" + json.dumps(response) + ");"
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["cinema"], "Cine Empire")
        self.assertEqual(
            result[0]["image"],
            "https://img.alternativateatral.com/scripts/es/poster.jpg",
        )
        self.assertEqual(
            result[0]["screenings"][0]["start_at"],
            "2026-12-22T20:30:00-03:00",
        )

    def test_malba_extracts_explicit_dates_and_recurring_schedule_note(self):
        source = """
            <div class="elementor e-loop-item">
              <a href="/evento/annemarie/"><img src="/poster.jpg"></a>
              <h2>Annemarie</h2>
              <p>Viernes 11 y 18 de diciembre a las 19:00</p>
            </div>
            <div class="elementor e-loop-item">
              <a href="/evento/nocturna/"><img src="/nocturna.jpg"></a>
              <h2>Cineclub Nocturna</h2>
              <p>Sábados a las 24:00</p>
            </div>
        """
        now = datetime(2026, 12, 18, 16, tzinfo=listing.LOCAL_TZ)

        result = listing.parse_malba(source, now)

        self.assertEqual(len(result), 2)
        self.assertEqual(
            [item["start_at"] for item in result[0]["screenings"]],
            ["2026-12-11T19:00:00-03:00", "2026-12-18T19:00:00-03:00"],
        )
        self.assertEqual(result[0]["image"], "https://malba.org.ar/poster.jpg")
        self.assertEqual(result[1]["screenings"], [])
        self.assertEqual(result[1]["schedule_note"], "Sábados a las 24:00")

        future = listing.merge_listings([], result, now)
        annemarie = next(item for item in future if item["title"] == "Annemarie")
        self.assertEqual(
            [item["start_at"] for item in annemarie["screenings"]],
            ["2026-12-18T19:00:00-03:00"],
        )
        nocturna = next(item for item in future if item["title"] == "Cineclub Nocturna")
        self.assertEqual(nocturna["schedule_note"], "Sábados a las 24:00")

    def test_lumiton_extracts_movie_event_and_ignores_non_cinema(self):
        source = """
            <article class="evento tipo-cine" data-event="1" data-date="2026-12-19"
                     data-locations='["cine-york"]'>
              <a href="/evento/modelo-73/"><img src="/modelo.jpg"></a>
              <h3>Modelo 73</h3><span>20:30hs</span>
            </article>
            <article class="evento tipo-taller" data-event="2" data-date="2026-12-19">
              <h3>Taller</h3><span>16:00hs</span>
            </article>
        """

        result = listing.parse_lumiton(source)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["title"], "Modelo 73")
        self.assertEqual(result[0]["cinema"], "Lumiton - Cine York")
        self.assertEqual(result[0]["image"], "https://lumiton.ar/modelo.jpg")
        self.assertEqual(
            result[0]["screenings"][0]["start_at"],
            "2026-12-19T20:30:00-03:00",
        )

    def test_merge_removes_only_expired_screenings(self):
        now = datetime(2026, 12, 20, 12, tzinfo=listing.LOCAL_TZ)
        previous = [
            {
                "id": "empire:101",
                "cinema": "Cine Empire",
                "title": "Película",
                "screenings": [
                    {"start_at": "2026-12-19T20:00:00-03:00"},
                    {"start_at": "2026-12-20T12:00:00-03:00"},
                    {"start_at": "2026-12-22T20:00:00-03:00"},
                ],
            }
        ]
        scraped = [
            {
                "id": "empire:101",
                "cinema": "Cine Empire",
                "title": "Película",
                "screenings": [
                    {"start_at": "2026-12-24T20:00:00-03:00"},
                ],
            }
        ]

        result = listing.merge_listings(previous, scraped, now)

        self.assertEqual(
            [item["start_at"] for item in result[0]["screenings"]],
            ["2026-12-22T20:00:00-03:00", "2026-12-24T20:00:00-03:00"],
        )

    def test_movie_is_removed_when_its_last_screening_expires(self):
        source_listing = {
            "id": "malba:movie",
            "cinema": "MALBA Cine",
            "title": "Película",
            "screenings": [
                {"start_at": "2026-12-18T16:55:00-03:00"},
                {"start_at": "2026-12-18T17:00:00-03:00"},
            ],
        }
        before_last = datetime(2026, 12, 18, 16, 56, tzinfo=listing.LOCAL_TZ)
        after_last = datetime(2026, 12, 18, 17, 1, tzinfo=listing.LOCAL_TZ)

        current = listing.merge_listings([], [source_listing], before_last)
        expired = listing.merge_listings(current, [source_listing], after_last)

        self.assertEqual(
            [item["start_at"] for item in current[0]["screenings"]],
            ["2026-12-18T17:00:00-03:00"],
        )
        self.assertEqual(expired, [])

    def test_missing_poster_search_uses_free_commons_media_and_keeps_attribution(self):
        response = {
            "query": {
                "pages": {
                    "10": {
                        "index": 1,
                        "title": "File:Test Film poster noncommercial.jpg",
                        "imageinfo": [
                            {
                                "thumburl": "https://upload.wikimedia.org/noncommercial.jpg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Test_Film_poster_noncommercial.jpg",
                                "extmetadata": {
                                    "LicenseShortName": {"value": "CC BY-NC 4.0"},
                                    "Artist": {"value": "Noncommercial Artist"},
                                },
                            }
                        ],
                    },
                    "11": {
                        "index": 2,
                        "title": "File:Test Film poster.jpg",
                        "imageinfo": [
                            {
                                "thumburl": "https://upload.wikimedia.org/poster.jpg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Test_Film_poster.jpg",
                                "extmetadata": {
                                    "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                    "Artist": {"value": "<a>Film Artist</a>"},
                                },
                            }
                        ],
                    }
                }
            }
        }
        result = listing.search_wikimedia_poster(
            "Test Film",
            fetcher=lambda _url: json.dumps(response),
        )

        self.assertEqual(result["image"], "https://upload.wikimedia.org/poster.jpg")
        self.assertEqual(
            result["source_url"],
            "https://commons.wikimedia.org/wiki/File:Test_Film_poster.jpg",
        )
        self.assertEqual(result["credit"], "Film Artist — CC BY-SA 4.0")

    def test_poster_fallback_replaces_generic_art_and_survives_daily_refresh(self):
        movie = {
            "id": "empire:poster",
            "cinema": "Cine Empire",
            "title": "Película sin afiche",
            "image": "https://static.alternativateatral.com/img/sinimagen.gif",
            "screenings": [],
        }
        poster = {
            "image": "https://upload.wikimedia.org/poster.jpg",
            "source_url": "https://commons.wikimedia.org/wiki/File:poster.jpg",
            "credit": "Artista — CC BY 4.0",
        }
        listing.fill_missing_posters([movie], poster_search=lambda _title: poster)

        self.assertEqual(movie["image"], poster["image"])
        self.assertEqual(movie["poster_source"], poster["source_url"])
        refreshed = listing.merge_listings(
            [movie],
            [
                {
                    "id": movie["id"],
                    "cinema": movie["cinema"],
                    "title": movie["title"],
                    "image": "https://static.alternativateatral.com/img/sinimagen.gif",
                    "screenings": [],
                }
            ],
            datetime(2026, 12, 18, 12, tzinfo=listing.LOCAL_TZ),
        )

        self.assertEqual(refreshed[0]["image"], poster["image"])
        self.assertEqual(refreshed[0]["poster_source"], poster["source_url"])

    def test_unscheduled_movies_are_shown_only_while_source_lists_them(self):
        now = datetime(2026, 12, 20, 12, tzinfo=listing.LOCAL_TZ)
        movie = {
            "id": "empire:102",
            "cinema": "Cine Empire",
            "title": "Película sin horario publicado",
            "screenings": [],
        }

        current = listing.merge_listings([], [movie], now)
        removed = listing.merge_listings(current, [], now)

        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["screenings"], [])
        self.assertEqual(removed, [])

    def test_feed_is_valid_rss_and_contains_showtime(self):
        updated_at = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        movies = [
            {
                "id": "empire:101",
                "cinema": "Cine Empire",
                "title": "Película",
                "image": "https://example.test/poster.jpg",
                "source_url": "https://example.test/movie",
                "screenings": [{"start_at": "2026-12-22T20:00:00-03:00"}],
            },
            {
                "id": "empire:102",
                "cinema": "Cine Empire",
                "title": "Sin horario",
                "image": "https://example.test/second-poster.jpg",
                "source_url": "https://example.test/second-movie",
                "screenings": [],
                "schedule_note": "Sábados a las 24:00",
                "poster_source": "https://commons.wikimedia.org/wiki/File:second-poster.jpg",
                "poster_credit": "Artista — CC BY 4.0",
                "published_at": "2026-12-18T12:00:00+00:00",
            },
        ]

        document = listing.rss_document(movies, updated_at)
        root = ET.fromstring(document)

        self.assertEqual(root.tag, "rss")
        self.assertIn(b"2026-12-22T20:00:00-03:00", document)
        self.assertIn(b"22/12/2026 20:00", document)
        self.assertIn(b"poster.jpg", document)
        self.assertIn(b"S\xc3\xa1bados a las 24:00", document)
        self.assertIn(b"Fuente del afiche", document)
        self.assertIn(b"Artista", document)
        self.assertEqual(len(root.findall("./channel/item")), 2)


if __name__ == "__main__":
    unittest.main()
