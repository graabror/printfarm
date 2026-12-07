"""Public key for the releases (Ed25519). Made with packaging/release.py keygen.

The app installs only updates signed with the secret part (secrets/release-signing.key, outside Git). If the
key is changed, new packages must be installed by hand once.
"""
PUBLIC_KEY = "mQZFL/n21fke/4ILp86q/cAfkzaBHLYu2lptR3TVrJo="
