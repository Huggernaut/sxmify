import requests
from bs4 import BeautifulSoup
import re
import json
import os

from urllib.parse import urlparse, parse_qs



USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'

def _build_station_entry(station_id, raw_name, channel_num):
    if str(channel_num).isdigit():
        num = int(channel_num)
        display_name = f"{num} - {raw_name}"
    else:
        num = 9999
        display_name = raw_name

    return {
        'id': station_id,
        'url': f"https://xmplaylist.com/station/{station_id}",
        'number': num,
        'display_name': display_name,
        'name': display_name
    }

# Fetch and parse all SiriusXM stations from xmplaylist.com
def get_stations():
    # Try the JSON station list API first so HTML layout changes don't break names/numbers
    api_url = "https://xmplaylist.com/api/station"
    try:
        stations = []
        seen_ids = set()
        next_url = api_url
        while next_url:
            resp = requests.get(next_url, headers={'User-Agent': USER_AGENT})
            if resp.status_code != 200:
                stations = []
                break
            data = resp.json()
            for item in data.get('results', []):
                station_id = item.get('deeplink')
                raw_name = (item.get('name') or '').strip()
                channel_num = str(item.get('number') or '').strip()
                if station_id and raw_name and station_id not in seen_ids:
                    seen_ids.add(station_id)
                    stations.append(_build_station_entry(station_id, raw_name, channel_num))
            next_url = data.get('next')
            if next_url and next_url.startswith('http:'):
                next_url = next_url.replace('http:', 'https:')
        if stations:
            stations.sort(key=lambda x: (x['number'], x['name']))
            return stations
    except Exception as e:
        print(f"Station API fallback triggered: {e}")

    # Fallback to scraping the HTML directory
    url = "https://xmplaylist.com/station"
    try:
        print(f"Fetching stations from {url}...")
        response = requests.get(url, headers={'User-Agent': USER_AGENT})
        print(f"Station Fetch Status: {response.status_code}")
        response.raise_for_status()
    except Exception as e:
        print(f"Error fetching stations: {e}")
        return []

    soup = BeautifulSoup(response.text, 'html.parser')
    filtered_stations = []
    seen_ids = set()
    
    links = soup.find_all('a', href=re.compile(r'^/station/[a-zA-Z0-9]+$'))
    
    for link in links:
        href = link.get('href')
        station_id = href.split('/')[-1]
        if station_id in seen_ids:
            continue
        seen_ids.add(station_id)
        
        number_el = link.find('span', class_=re.compile(r'text-slate-500'))
        number_text = re.sub(r'\D', '', number_el.text) if number_el else ""
        
        name_el = link.find('span', attrs={'title': True}) or link.find(['div', 'span'], class_=re.compile(r'truncate'))
        raw_name = (name_el.get('title') or name_el.text).strip() if name_el else link.text.strip()

        filtered_stations.append(_build_station_entry(station_id, raw_name, number_text))

    filtered_stations.sort(key=lambda x: (x['number'], x['name']))
        
    if not filtered_stations:
        print("No stations found after scraping.")
        return []

    return filtered_stations

# Query xmplaylist API for a specific station
def fetch_from_api(station_id, mode, days=None, limit=60):
    base_api = f"https://xmplaylist.com/api/station/{station_id}"
    
    if mode == 'newest':
        url = f"{base_api}/newest"
        return fetch_all_results(url, limit)
    elif mode == 'most_heard':
        url = f"{base_api}/most-heard"
        params = {}
        if days:
            params['days'] = days
        return fetch_all_results(url, limit, params)
    else:
        return fetch_paged_results(base_api, limit)

def fetch_all_results(url, limit, params=None):
    print(f"API Fetch: {url} params={params}")
    try:
        resp = requests.get(url, params=params, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'})
        if resp.status_code != 200:
            print(f"API Error {resp.status_code}")
            return []
        
        data = resp.json()
        results = data.get('results', [])
        if not results and isinstance(data, list):
            results = data
            
        return process_api_results(results[:limit])
    except Exception as e:
        print(f"API Exception: {e}")
        return []

# Paginate recent tracks API endpoint
def fetch_paged_results(url, target_count):
    all_tracks = []
    next_url = url
    
    while next_url and len(all_tracks) < target_count:
        print(f"Fetching Page: {next_url}")
        try:
            resp = requests.get(next_url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'})
            if resp.status_code != 200:
                break
            
            data = resp.json()
            results = data.get('results', [])
            all_tracks.extend(process_api_results(results))
            
            next_url = data.get('next')
            if next_url and next_url.startswith('http:'):
                next_url = next_url.replace('http:', 'https:')
                
        except Exception as e:
            print(f"Pagination Error: {e}")
            break
            
    return all_tracks[:target_count]

def process_api_results(results):
    tracks = []
    for item in results:
        try:
            spotify_id = item.get('spotify', {}).get('id')
                
            track_obj = item.get('track', {})
            title = track_obj.get('title')
            artists = track_obj.get('artists', [])
            artist = artists[0] if artists else "Unknown"
            
            if not title:
                continue
            

                 
            image_url = item.get('spotify', {}).get('albumImageSmall')
            if not image_url:
                 image_url = item.get('spotify', {}).get('albumImageMedium')
                 
            track_id = spotify_id if spotify_id else f"ytm_{title}_{artist}"

            tracks.append({
                'id': track_id,
                'title': title,
                'artist': artist,
                'image_url': image_url
            })
        except Exception as e:
            continue
    return tracks

# Main scrape entrypoint for a given station URL
def scrape_tracks(url, limit=60):
    print(f"Scraping {url} with limit {limit}...")
    
    parsed = urlparse(url)
    path_parts = parsed.path.strip('/').split('/')    
    if len(path_parts) >= 2 and path_parts[0] == 'station':
        station_id = path_parts[1]
        mode = 'recent'
        days = None
        
        if len(path_parts) > 2:
            if path_parts[2] == 'newest':
                mode = 'newest'
            elif path_parts[2] == 'most-heard':
                mode = 'most_heard'
                qs = parse_qs(parsed.query)
                days = qs.get('days', [None])[0]
        
        print(f"Detected Station: {station_id}, Mode: {mode}, Days: {days}")
        return fetch_from_api(station_id, mode, days, limit)

    print("URL pattern not recognized. Returning empty.")
    return []
