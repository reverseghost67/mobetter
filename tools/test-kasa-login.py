"""Check the saved Kasa login: tries every plug on the network and reports which ones it can read. Prints no secrets."""
import asyncio, sys
sys.path.insert(0, r"C:\MediaTools\MoBetter-Office")
from kasa_plugs import load_login
from kasa import Discover

async def main():
    creds = load_login()
    print("login file:", "found and readable" if creds else "NOT found or can't be decrypted")
    found = await Discover.discover(discovery_timeout=10, credentials=creds)
    for ip, dev in sorted(found.items()):
        try:
            await dev.update()
            print(f"  OK   {ip:15} {dev.alias!r:35} {dev.model}  on={dev.is_on}  mac={dev.mac}")
        except Exception as e:
            print(f"  FAIL {ip:15} {type(e).__name__}")
asyncio.run(main())
