from abc import ABC, abstractmethod

# Base interface for music streaming platform clients
class BaseStreamingClient(ABC):
    @abstractmethod
    def search_track(self, title, artist):
        pass

    @abstractmethod
    def create_playlist_and_add_tracks(self, track_ids, station_id="unknown", scrape_type="recent", days=None, station_name=None, custom_name=None, cumulative=False):
        pass
