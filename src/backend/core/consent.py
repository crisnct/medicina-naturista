"""Version of the terms and privacy text the consent screen shows.

Bump it whenever that text changes in substance: a session whose recorded version differs is
refused until the user accepts again, and the frontend asks again when its stored version differs.
"""

CONSENT_VERSION = "v1.0"
