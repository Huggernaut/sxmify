import os
import datetime
import re
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from ytmusicapi import YTMusic

SCOPES = ['https://www.googleapis.com/auth/youtube']

# OAuth flow for web login
def get_google_auth_flow(redirect_uri):
    client_id = os.environ.get("GOOGLE_CLIENT_ID")
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET")
    
    if not client_id or not client_secret:
        raise ValueError("Missing GOOGLE_CLIENT_ID or GOOGLE_CLIENT_SECRET")
    
    client_config = {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri]
        }
    }
    
    flow = Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        redirect_uri=redirect_uri
    )
    return flow

# Search song on YouTube Music to get its videoId
def search_track_google(yt, title, artist):
    query = f"{title} {artist}"
    try:
        results = yt.search(query, filter="songs", limit=1)
        if results:
            return results[0].get('videoId')
    except Exception as e:
        print(f"Error searching for {query} on YTMusic API: {e}")
    return None

# Create or update playlist using official YouTube Data API v3
def create_playlist_and_add_tracks_google(credentials_dict, track_details, station_id="unknown", scrape_type="recent", days=None, station_name=None, custom_name=None, cumulative=False):
    credentials = Credentials(**credentials_dict)
    youtube = build('youtube', 'v3', credentials=credentials)
    
    if custom_name:
        playlist_name = custom_name
    else:
        if station_name:
            name_suffix = re.sub(r'^\d+\s+-\s+', '', station_name)
        else:
            name_suffix = station_id.replace('-', ' ').title() if station_id != "unknown" else "Unknown Station"
        
        if scrape_type == 'newest':
            playlist_name = f"XM: {name_suffix} - Newest Additions"
        elif scrape_type == 'most_heard':
            timeframe = f" ({days} Days)" if days else ""
            playlist_name = f"XM: {name_suffix} - Most Played {timeframe}"
        else:
            playlist_name = f"XM: {name_suffix} - Recently Played"
             
    date_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    description = f"Last updated: {date_str}"
    
    existing_playlist_id = None
    
    # Find existing playlist (paginate since accounts can have >50 playlists)
    print(f"Searching for existing playlist '{playlist_name}' (Google API)...")
    try:
        page_token = None
        while True:
            request = youtube.playlists().list(
                part="snippet",
                mine=True,
                maxResults=50,
                pageToken=page_token
            )
            response = request.execute()
            for pl in response.get('items', []):
                if pl['snippet']['title'] == playlist_name:
                    existing_playlist_id = pl['id']
                    break
            page_token = response.get('nextPageToken')
            if existing_playlist_id or not page_token:
                break
    except Exception as e:
        print(f"Error fetching playlists (Google API): {e}")
        
    if existing_playlist_id and not cumulative:
        print(f"Found existing playlist '{playlist_name}'. Recreating...")
        try:
            youtube.playlists().delete(id=existing_playlist_id).execute()
        except Exception as e:
            print(f"Error deleting playlist: {e}")
        existing_playlist_id = None
        
    was_existing = bool(existing_playlist_id)
    if not existing_playlist_id:
        print(f"Creating new playlist '{playlist_name}'...")
        try:
            request = youtube.playlists().insert(
                part="snippet,status",
                body={
                  "snippet": {
                    "title": playlist_name,
                    "description": description
                  },
                  "status": {
                    "privacyStatus": "public"
                  }
                }
            )
            response = request.execute()
            existing_playlist_id = response['id']
        except Exception as e:
            print(f"Error creating playlist: {e}")
            raise RuntimeError(f"Error creating playlist: {e}") from e

    # Search video IDs in parallel
    video_ids = []
    yt = YTMusic()
    
    from concurrent.futures import ThreadPoolExecutor
    
    def search_worker(track):
        return search_track_google(yt, track['title'], track['artist'])
        
    with ThreadPoolExecutor(max_workers=10) as executor:
        results = executor.map(search_worker, track_details)
        for res in results:
            if res:
                video_ids.append(res)

    # Dedupe and skip tracks already present when updating a cumulative playlist
    existing_video_ids = set()
    if cumulative and existing_playlist_id:
        try:
            page_token = None
            while True:
                pl_resp = youtube.playlistItems().list(
                    part="snippet",
                    playlistId=existing_playlist_id,
                    maxResults=50,
                    pageToken=page_token
                ).execute()
                for item in pl_resp.get('items', []):
                    vid = item.get('snippet', {}).get('resourceId', {}).get('videoId')
                    if vid:
                        existing_video_ids.add(vid)
                page_token = pl_resp.get('nextPageToken')
                if not page_token:
                    break
        except Exception as e:
            print(f"Error fetching existing playlist items: {e}")

    seen_ids = set(existing_video_ids)
    filtered_video_ids = []
    for vid in video_ids:
        if vid not in seen_ids:
            seen_ids.add(vid)
            filtered_video_ids.append(vid)
    video_ids = filtered_video_ids

    if video_ids:
        print(f"Adding {len(video_ids)} tracks to playlist {existing_playlist_id}...")
        inserted_count = 0
        for vid in video_ids:
            try:
                body = {
                    "snippet": {
                        "playlistId": existing_playlist_id,
                        "resourceId": {
                            "kind": "youtube#video",
                            "videoId": vid
                        }
                    }
                }
                
                if cumulative:
                    body["snippet"]["position"] = inserted_count
                
                request = youtube.playlistItems().insert(
                    part="snippet",
                    body=body
                )
                request.execute()
                inserted_count += 1
            except HttpError as e:
                print(f"Error adding video {vid}: {e}")
                if getattr(e, 'resp', None) and e.resp.status == 403 and 'quotaExceeded' in str(e):
                    raise RuntimeError(f"YouTube API daily quota exceeded: {e}") from e

    # Refresh the playlist description timestamp when updating an existing playlist
    if was_existing and existing_playlist_id:
        try:
            updated_desc = f"Last updated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            youtube.playlists().update(
                part="snippet",
                body={
                    "id": existing_playlist_id,
                    "snippet": {
                        "title": playlist_name,
                        "description": updated_desc
                    }
                }
            ).execute()
        except HttpError as e:
            print(f"Error updating playlist description: {e}")
            if getattr(e, 'resp', None) and e.resp.status == 403 and 'quotaExceeded' in str(e):
                raise RuntimeError(f"YouTube API daily quota exceeded: {e}") from e
        except Exception as e:
            print(f"Error updating playlist description: {e}")
                
    return f"https://music.youtube.com/playlist?list={existing_playlist_id}"
