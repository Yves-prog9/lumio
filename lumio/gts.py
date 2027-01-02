"""Connexion en lecture seule au service Open Data (OData) de GTS.

Aucune dépendance supplémentaire : HTTP JSON et authentification Basic de Qt/Python.
Le mot de passe n'est ni journalisé ni ajouté aux URL. Le transport est injectable
pour tester la pagination et les conversions sans compte GTS.
"""
import base64
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from .langue import tr, trf

BASE_URL = 'https://gts.health/fastapi/odata/v1/'
TRACK_INDEX = 'track_table_names'
TRACK_TABLE = 'track_tracking_round_{0}'
RAW_TRACK = 'raw_track/{0}'
MAX_PAGE_SIZE = 50000


class GTSError(ValueError):
    """Erreur de connexion ou de réponse GTS, à présenter telle quelle à l'utilisateur."""


class GTSCancelled(Exception):
    """Import interrompu par l'utilisateur entre deux pages."""


def _http_json(url, headers, timeout):
    """Exécute une GET JSON. Signature volontairement simple pour les tests."""
    request = Request(url, headers={'Accept': 'application/json', **headers}, method='GET')
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except HTTPError as exc:
        try:
            body = exc.read().decode('utf-8', 'replace').strip()
        except Exception:
            body = ''
        if exc.code in (401, 403):
            raise GTSError(tr('GTS refuse la connexion : vérifiez le nom d’utilisateur, le mot de passe et '
                              'l’autorisation « API access » du compte.')) from exc
        if exc.code == 429:
            raise GTSError(tr('GTS limite temporairement les requêtes. Patientez, puis réessayez.')) from exc
        detail = trf('Erreur HTTP {0} de GTS.', exc.code)
        if body:
            detail += ' ' + body[:500]
        raise GTSError(detail) from exc
    except URLError as exc:
        raise GTSError(trf('Impossible de joindre GTS : {0}', exc.reason)) from exc
    except TimeoutError as exc:
        raise GTSError(tr('GTS ne répond pas dans le délai imparti.')) from exc
    try:
        data = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise GTSError(tr('La réponse de GTS n’est pas un JSON valide.')) from exc
    if isinstance(data, dict) and data.get('error'):
        raise GTSError(trf('GTS signale une erreur : {0}', str(data['error'])[:500]))
    return data


def normalise_base(url):
    """URL racine OData en HTTPS, sans identifiant ni paramètres dans l’adresse."""
    url = (url or BASE_URL).strip()
    if not re.match(r'^https?://', url, re.I):
        url = 'https://' + url
    parts = urlsplit(url)
    if parts.scheme.lower() != 'https' or not parts.hostname:
        raise GTSError(tr('Le serveur GTS doit utiliser une adresse HTTPS valide.'))
    if parts.username or parts.password or parts.query or parts.fragment:
        raise GTSError(tr('L’adresse du serveur ne doit contenir ni identifiant, ni paramètres.'))
    path = parts.path.rstrip('/') + '/'
    if not path.endswith('/fastapi/odata/v1/'):
        path += 'fastapi/odata/v1/'
    return urlunsplit(('https', parts.netloc, path, '', ''))


def rounds_from_rows(rows):
    """Extrait les Tracking Rounds de la table d’index, sans supposer son libellé exact."""
    rounds = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        table = None
        for value in row.values():
            if isinstance(value, str):
                match = re.search(r'track_tracking_round_(\d+)', value, re.I)
                if match:
                    table = match.group(0)
                    round_id = int(match.group(1))
                    break
        if table is None:
            continue
        label = ''
        for key, value in row.items():
            plain = re.sub(r'[^a-z0-9]', '', str(key).lower())
            if plain in ('trackinground', 'trackingroundname', 'trackingroundlabel', 'name', 'label', 'title'):
                if value not in (None, '') and str(value) != table:
                    label = str(value)
                    break
        if round_id not in rounds or label:
            rounds[round_id] = {'id': round_id, 'table': table, 'name': label or table}
    return sorted(rounds.values(), key=lambda r: -r['id'])


def _plain_key(value):
    return re.sub(r'[^a-z0-9]', '', str(value).lower())


def _number(value):
    if value in (None, ''):
        return None
    try:
        number = float(str(value).strip().replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float('inf') else None


def row_to_point(row):
    """Convertit une ligne OData en attributs Lumio ; None si les coordonnées sont invalides."""
    if not isinstance(row, dict):
        return None
    values = {_plain_key(k): v for k, v in row.items()}

    def get(*names):
        for name in names:
            key = _plain_key(name)
            if key in values and values[key] not in (None, ''):
                return values[key]
        return None

    lat, lon = _number(get('Lat', 'Latitude')), _number(get('Lon', 'Long', 'Longitude'))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    team = get('Team_Code', 'Team Code', 'team', 'equipe')
    gps_time = get('GPS_Timestamp_UTC', 'GPS Timestamp (UTC)', 'GPS_Timestamp', 'GPS Time')
    phone_time = get('Phone_Timestamp_UTC', 'Phone Timestamp (UTC)', 'Phone_Timestamp')
    temp = get('temp_c', 'temperature_c', 'temperature', 'temp')
    if temp is None:
        temp = next((v for k, v in values.items() if 'temp' in k and 'time' not in k), None)
    valid = get('Valid')
    if isinstance(valid, str) and valid.strip() in ('0', '1'):
        valid = int(valid)
    elif isinstance(valid, bool):
        valid = int(valid)
    return {
        'team_code': str(team).strip() if team is not None else '',
        'gps_time': gps_time.isoformat() if isinstance(gps_time, (date, datetime)) else str(gps_time or ''),
        'phone_time': phone_time.isoformat() if isinstance(phone_time, (date, datetime)) else str(phone_time or ''),
        'latitude': lat,
        'longitude': lon,
        'username': str(get('Username', 'User') or ''),
        'imei': str(get('IMEI', 'Device_ID') or ''),
        'valid': valid,
        'accuracy_m': _number(get('Accuracy', 'Accuracy m', 'Accuracy_m')),
        'speed_mps': _number(get('Speed_mps', 'Speed mps', 'Speed')),
        'track_id': str(get('id', 'Track_ID', 'Track ID') or ''),
        'temp_c': _number(temp),
    }


class GTSClient:
    """Petit client OData en lecture seule, avec pagination et fenêtres de 24 h."""

    def __init__(self, username, password, base_url=BASE_URL, timeout=60, opener=None):
        if not username or not password:
            raise GTSError(tr('Saisissez le nom d’utilisateur et le mot de passe du compte GTS avec accès API.'))
        self.base_url = normalise_base(base_url)
        self.timeout = timeout
        self.opener = opener or _http_json
        token = base64.b64encode(f'{username}:{password}'.encode('utf-8')).decode('ascii')
        self._auth = {'Authorization': 'Basic ' + token}

    def _url(self, path):
        return urljoin(self.base_url, path)

    def _check_next(self, url):
        """Ne jamais envoyer le mot de passe à une autre origine via nextLink."""
        base, nxt = urlsplit(self.base_url), urlsplit(url)
        base_port = base.port or 443
        next_port = nxt.port or (443 if nxt.scheme == 'https' else 80)
        if (nxt.scheme.lower() != 'https' or nxt.hostname != base.hostname
                or nxt.username or nxt.password or next_port != base_port
                or not nxt.path.startswith(base.path)):
            raise GTSError(tr('GTS a renvoyé un lien de pagination non sûr ; import interrompu.'))
        return url

    def pages(self, path, params=None, tick=lambda total: None):
        """Yield les pages de lignes ; suit exactement @odata.nextLink."""
        url = self._url(path)
        if params:
            url += ('&' if '?' in url else '?') + urlencode(params)
        headers = {**self._auth, 'Prefer': f'odata.maxpagesize={MAX_PAGE_SIZE}'}
        seen, total = set(), 0
        while url:
            if url in seen:
                raise GTSError(tr('La pagination GTS boucle sur la même page.'))
            seen.add(url)
            data = self.opener(url, headers, self.timeout)
            if not isinstance(data, dict) or not isinstance(data.get('value'), list):
                raise GTSError(tr('La réponse de GTS ne contient pas de liste « value ».'))
            page = data['value']
            total += len(page)
            tick(total)
            yield page
            next_link = data.get('@odata.nextLink')
            url = self._check_next(next_link) if next_link else None

    def list_rounds(self, tick=lambda total: None):
        rows = [row for page in self.pages(TRACK_INDEX, tick=tick) for row in page]
        return rounds_from_rows(rows)

    @staticmethod
    def _day(value):
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        raise GTSError(tr('Les dates de début et de fin sont requises pour l’export par fenêtres de 24 h.'))

    def iter_tracks(self, round_id, start=None, end=None, tick=lambda total: None):
        """Itère les points d’un round ; avec dates, utilise raw_track par jours UTC."""
        try:
            round_id = int(round_id)
        except (TypeError, ValueError) as exc:
            raise GTSError(tr('L’identifiant du Tracking Round doit être numérique.')) from exc
        if round_id <= 0:
            raise GTSError(tr('L’identifiant du Tracking Round doit être un entier positif.'))
        if start is None and end is None:
            for page in self.pages(TRACK_TABLE.format(round_id), tick=tick):
                yield from page
            return
        if start is None or end is None:
            raise GTSError(tr('Choisissez à la fois la date de début et la date de fin.'))
        first, last = self._day(start), self._day(end)
        if first > last:
            raise GTSError(tr('La date de début doit précéder la date de fin.'))
        cursor = datetime.combine(first, time.min, tzinfo=timezone.utc)
        stop = datetime.combine(last + timedelta(days=1), time.min, tzinfo=timezone.utc)
        total = 0
        while cursor < stop:
            following = min(cursor + timedelta(days=1), stop)
            fmt = lambda d: d.strftime('%Y-%m-%dT%H:%M:%SZ')
            params = {'$filter': f'GPS_Timestamp_UTC ge {fmt(cursor)} and GPS_Timestamp_UTC lt {fmt(following)}'}
            base = total

            def progress(n, base=base):
                tick(base + n)

            for page in self.pages(RAW_TRACK.format(round_id), params, progress):
                total += len(page)
                yield from page
            cursor = following
