"""What's on in New York: one small module per source, and one way to put them together.

    model.py     what every source turns its rows into (EventItem), and text cleaning
    links.py     which links we dare to show (untrusted text!)
    parks.py     NYC Parks events, next 14 days
    permits.py   NYC permitted events, without the routine bookings
    places.py    from a permit's location text to a point on the map, or to "don't know"
    merge.py     the same event from two sources becomes one

To add a source (a ticket source, the NYC Events Calendar): write a module with
NAME, CREDIT and fetch(get_json, now) -> list[EventItem], and add it to SOURCES
in nyc_pulse/fetcher/events.py. Nothing else has to change.
"""
