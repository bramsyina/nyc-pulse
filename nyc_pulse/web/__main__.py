"""Start the website on http://127.0.0.1:5000 with:  python -m nyc_pulse.web"""

from nyc_pulse.web import create_app

create_app().run(host="127.0.0.1", port=5000, debug=False)
