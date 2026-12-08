import os
import urllib.parse
import requests
from logger import log_command, log_error
from voice import speak


def getWeather(city, speak_out=True):
    if not city:
        msg = "Which city's weather would you like to check?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    api_key = os.getenv("OPENWEATHER_API_KEY", "").strip()

    if api_key and api_key != "YOUR_OPENWEATHER_API_KEY":
        url = f"https://api.openweathermap.org/data/2.5/weather?q={urllib.parse.quote(city)}&appid={api_key}&units=metric"
        try:
            res = requests.get(url, timeout=5)
            data = res.json()
            if res.status_code == 200 and str(data.get("cod")) == "200":
                temp = data["main"]["temp"]
                desc = data["weather"][0]["description"]
                humidity = data["main"]["humidity"]
                wind_speed = data.get("wind", {}).get("speed", 0)
                icon = data["weather"][0].get("icon", "")

                msg = f"The temperature in {city} is {temp}°C with {desc}. Humidity is {humidity}%."
                if speak_out:
                    speak(msg)
                log_command(f"weather in {city}", msg)
                return {
                    "success": True,
                    "message": msg,
                    "city": city,
                    "temp": temp,
                    "description": desc,
                    "humidity": humidity,
                    "wind_speed": wind_speed,
                    "icon": f"https://openweathermap.org/img/wn/{icon}@2x.png" if icon else "",
                    "source": "OpenWeatherMap"
                }
        except Exception as e:
            log_error(f"OpenWeather API error for {city}", e)

    # Fallback to wttr.in
    try:
        url = f"https://wttr.in/{urllib.parse.quote(city)}?format=j1"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            data = res.json()
            current = data["current_condition"][0]
            temp = current["temp_C"]
            desc = current["weatherDesc"][0]["value"]
            humidity = current["humidity"]
            wind_kmh = current["windspeedKmph"]

            msg = f"In {city}, the temperature is {temp}°C with {desc}. Humidity is {humidity}%."
            if speak_out:
                speak(msg)
            log_command(f"weather in {city}", msg)
            return {
                "success": True,
                "message": msg,
                "city": city,
                "temp": float(temp),
                "description": desc,
                "humidity": int(humidity),
                "wind_speed": float(wind_kmh),
                "icon": "",
                "source": "wttr.in"
            }
    except Exception as e:
        log_error(f"wttr.in weather error for {city}", e)

    msg = f"Unable to fetch weather details for {city} (check internet connection)."
    if speak_out:
        speak(msg)
    return {
        "success": False,
        "message": msg,
        "city": city,
        "temp": "--",
        "description": "Offline / Unavailable",
        "humidity": "--",
        "wind_speed": "--",
        "icon": "",
        "source": "Offline"
    }
