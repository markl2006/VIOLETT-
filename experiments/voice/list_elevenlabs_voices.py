import os
import aiohttp
import asyncio
from dotenv import load_dotenv

from violett.paths import PROJECT_ROOT

load_dotenv(PROJECT_ROOT / ".env")
api_key = os.getenv('IRIS_ELEVENLABS_API_KEY')

async def main():
    headers = {'xi-api-key': api_key}
    async with aiohttp.ClientSession() as sess:
        async with sess.get('https://api.elevenlabs.io/v1/voices', headers=headers) as resp:
            if resp.status == 200:
                data = await resp.json()
                voices = data.get('voices', [])
                print(f"Total account voices: {len(voices)}")
                for v in voices:
                    category = v.get('category', '')
                    labels = v.get('labels', {})
                    gender = labels.get('gender', '')
                    description = labels.get('description', '') or labels.get('accent', '')
                    use_case = labels.get('use_case', '')
                    print(f"Name: {v['name']} | ID: {v['voice_id']} | Gender: {gender} | Category: {category} | Use: {use_case} | Desc: {description}")
            else:
                print(f"Status: {resp.status}")

asyncio.run(main())
