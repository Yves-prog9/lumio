# -*- coding: utf-8 -*-
"""Tests du connecteur GTS, sans réseau ni identifiants réels."""
import base64
import io
import json
from datetime import date
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from lumio import gts as G


class Transport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, dict(headers), timeout))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def client(transport):
    return G.GTSClient('tester', 'secret-not-stored', opener=transport)


def test_normalise_base_complete_et_impose_https():
    assert G.normalise_base('') == G.BASE_URL
    assert G.normalise_base('gts.health') == G.BASE_URL
    assert G.normalise_base('https://gts.health/') == G.BASE_URL
    assert G.normalise_base(G.BASE_URL) == G.BASE_URL
    assert G.normalise_base('https://example.org/custom') == 'https://example.org/custom/fastapi/odata/v1/'


def test_normalise_base_refuse_http_identifiants_parametres():
    for url in ('http://gts.health', 'https://user:pass@gts.health',
                'https://gts.health/?token=secret', 'https://gts.health/#fragment'):
        with pytest.raises(G.GTSError):
            G.normalise_base(url)


def test_rounds_depuis_lindex_sont_tries_et_dedoublonnes():
    rows = [
        {'Table_Name': 'track_tracking_round_8', 'Tracking_Round': 'Campagne 8'},
        {'table': 'TRACK_TRACKING_ROUND_12', 'name': 'Campagne 12'},
        {'table': 'track_tracking_round_8'},
        {'table': 'autre_table'},
        'ligne non tabulaire',
    ]
    rounds = G.rounds_from_rows(rows)
    assert [r['id'] for r in rounds] == [12, 8]
    assert rounds[1]['name'] == 'Campagne 8'
    assert rounds[0]['table'] == 'TRACK_TRACKING_ROUND_12'


def test_conversion_complete_dune_position_raw_track():
    point = G.row_to_point({
        'id': 91, 'Username': 'alice', 'Team_Code': 'KINKONDJA 001', 'IMEI': 12345,
        'GPS_Timestamp_UTC': '2026-11-03T08:15:20Z', 'Phone_Timestamp_UTC': '2026-11-03T08:15:24Z',
        'Lat': '-8,98', 'Lon': '25.70', 'Accuracy': 7.5, 'Speed_mps': '0.2',
        'Valid': True, 'temperature_c': '4.5',
    })
    assert point['track_id'] == '91'
    assert point['team_code'] == 'KINKONDJA 001'
    assert point['gps_time'] == '2026-11-03T08:15:20Z'
    assert point['latitude'] == -8.98 and point['longitude'] == 25.70
    assert point['valid'] == 1 and point['temp_c'] == 4.5
    assert point['imei'] == '12345'


def test_conversion_accepte_variantes_et_ecarte_coordonnees_invalides():
    point = G.row_to_point({'Team Code': 'E1', 'GPS Timestamp (UTC)': '2026-01-01T00:00:00Z',
                            'Latitude': 1, 'Longitude': 2, 'Valid': '0'})
    assert point['team_code'] == 'E1' and point['valid'] == 0
    for row in ({'Lat': None, 'Lon': 2}, {'Lat': 95, 'Lon': 2}, {'Lat': 1, 'Lon': 190},
                {'Lat': 'NaN', 'Lon': 2}, [], None):
        assert G.row_to_point(row) is None


def test_client_exige_des_identifiants_mais_ne_les_met_pas_dans_url():
    with pytest.raises(G.GTSError):
        G.GTSClient('', 'secret')
    transport = Transport({'value': []})
    assert list(client(transport).pages('track_table_names')) == [[]]
    url, headers, timeout = transport.calls[0]
    expected = base64.b64encode(b'tester:secret-not-stored').decode('ascii')
    assert headers['Authorization'] == 'Basic ' + expected
    assert headers['Prefer'] == 'odata.maxpagesize=50000'
    assert 'secret-not-stored' not in url and timeout == 60


def test_pagination_suit_nextlink_et_cumule_la_progression():
    next_link = G.BASE_URL + 'track_table_names?$skip=1'
    transport = Transport(
        {'value': [{'id': 1}], '@odata.nextLink': next_link},
        {'value': [{'id': 2}, {'id': 3}]},
    )
    ticks = []
    pages = list(client(transport).pages('track_table_names', tick=ticks.append))
    assert pages == [[{'id': 1}], [{'id': 2}, {'id': 3}]]
    assert ticks == [1, 3]
    assert transport.calls[1][0] == next_link


def test_pagination_refuse_une_fuite_dauthentification():
    unsafe = (
        'http://gts.health/fastapi/odata/v1/track_table_names?$skip=1',
        'https://autre.example/fastapi/odata/v1/track_table_names?$skip=1',
        'https://gts.health:444/fastapi/odata/v1/track_table_names?$skip=1',
        'https://gts.health/autre/chemin?$skip=1',
        'https://user:pass@gts.health/fastapi/odata/v1/track_table_names?$skip=1',
    )
    for link in unsafe:
        transport = Transport({'value': [], '@odata.nextLink': link})
        with pytest.raises(G.GTSError):
            list(client(transport).pages('track_table_names'))
        assert len(transport.calls) == 1       # le lien non sûr n’est jamais ouvert


def test_pagination_detecte_une_boucle_et_une_reponse_mal_formee():
    repeated = G.BASE_URL + 'track_table_names'
    transport = Transport({'value': [], '@odata.nextLink': repeated})
    with pytest.raises(G.GTSError):
        list(client(transport).pages('track_table_names'))
    transport = Transport({'rows': []})
    with pytest.raises(G.GTSError):
        list(client(transport).pages('track_table_names'))


def test_list_rounds_utilise_lindex_documente():
    transport = Transport({'value': [{'table': 'track_tracking_round_42', 'name': 'Jour 1'}]})
    rounds = client(transport).list_rounds()
    assert rounds == [{'id': 42, 'table': 'track_tracking_round_42', 'name': 'Jour 1'}]
    assert transport.calls[0][0] == G.BASE_URL + 'track_table_names'


def test_import_sans_dates_utilise_la_table_du_round():
    transport = Transport({'value': [{'Lat': 1, 'Lon': 2}]})
    rows = list(client(transport).iter_tracks(42))
    assert len(rows) == 1
    assert transport.calls[0][0] == G.BASE_URL + 'track_tracking_round_42'


def test_raw_track_decoupe_en_jours_utc_et_progresse_sans_remise_a_zero():
    next_link = G.BASE_URL + 'raw_track/7?$skip=2'
    transport = Transport(
        {'value': [{'id': 1}, {'id': 2}], '@odata.nextLink': next_link},
        {'value': [{'id': 3}]},
        {'value': [{'id': 4}, {'id': 5}]},
    )
    ticks = []
    rows = list(client(transport).iter_tracks(7, date(2026, 1, 1), date(2026, 1, 2), tick=ticks.append))
    assert [row['id'] for row in rows] == [1, 2, 3, 4, 5]
    assert ticks == [2, 3, 5]
    first_filter = parse_qs(urlsplit(transport.calls[0][0]).query)['$filter'][0]
    last_filter = parse_qs(urlsplit(transport.calls[2][0]).query)['$filter'][0]
    assert first_filter == ('GPS_Timestamp_UTC ge 2026-01-01T00:00:00Z and '
                            'GPS_Timestamp_UTC lt 2026-01-02T00:00:00Z')
    assert last_filter == ('GPS_Timestamp_UTC ge 2026-01-02T00:00:00Z and '
                           'GPS_Timestamp_UTC lt 2026-01-03T00:00:00Z')


def test_validation_du_round_et_des_dates():
    c = client(Transport())
    for round_id in ('abc', 0, -2):
        with pytest.raises(G.GTSError):
            list(c.iter_tracks(round_id))
    with pytest.raises(G.GTSError):
        list(c.iter_tracks(1, start=date(2026, 1, 1)))
    with pytest.raises(G.GTSError):
        list(c.iter_tracks(1, date(2026, 1, 2), date(2026, 1, 1)))


def test_annulation_entre_deux_pages():
    transport = Transport({'value': [{'id': 1}]})

    def cancel(total):
        raise G.GTSCancelled()

    with pytest.raises(G.GTSCancelled):
        list(client(transport).iter_tracks(1, tick=cancel))


def test_erreur_http_401_ne_divulgue_pas_le_mot_de_passe():
    original = G.urlopen
    try:
        def refuse(request, timeout):
            raise HTTPError(request.full_url, 401, 'Unauthorized', {}, io.BytesIO(b'secret-not-stored'))
        G.urlopen = refuse
        try:
            G._http_json(G.BASE_URL, {'Authorization': 'Basic private'}, 1)
        except G.GTSError as exc:
            assert 'API access' in str(exc)
            assert 'secret-not-stored' not in str(exc)
        else:
            raise AssertionError('Une GTSError était attendue')
    finally:
        G.urlopen = original


def test_erreur_json_odata_et_json_invalide_sont_explicites():
    original = G.urlopen
    try:
        class Response:
            def __init__(self, payload):
                self.payload = payload
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return self.payload

        G.urlopen = lambda request, timeout: Response(json.dumps({'error': {'message': 'round absent'}}).encode())
        with pytest.raises(G.GTSError):
            G._http_json(G.BASE_URL, {}, 1)
        G.urlopen = lambda request, timeout: Response(b'<html>maintenance</html>')
        with pytest.raises(G.GTSError):
            G._http_json(G.BASE_URL, {}, 1)
    finally:
        G.urlopen = original
