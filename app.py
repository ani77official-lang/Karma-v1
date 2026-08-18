"""
Karma AI v4 — Premium Multi-AI Chat
Python backend: AI calls (Sarvam + Gemini), auto tool-calling, live data
Run: python app.py  (then open http://localhost:5000)
"""
import os
import re
import json
import datetime
import base64
import requests
from urllib.parse import quote
from flask import Flask, request, jsonify, send_from_directory, Response

app = Flask(__name__, static_folder="static", static_url_path="")

# === API Keys ===
def _get_key(name):
    val = os.environ.get(name, "")
    if val:
        return val
    _defaults = {
        "SARVAM_API_KEY": "sk_dhlmlrwy_QsNPyshde3FCwZICjg03GbRk",
        "GEMINI_API_KEY": "AQ.Ab8RN6LAFVxKydVCVtGe68132UJV8sz4opENrAa3M1ZlWPAasg",
    }
    return _defaults.get(name, "")

SARVAM_KEY = _get_key("SARVAM_API_KEY")
GEMINI_KEY = _get_key("GEMINI_API_KEY")

SARVAM_URL = "https://api.sarvam.ai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent"

SYSTEM_PROMPT = (
    "You are Karma AI, a friendly, helpful assistant. Answer clearly and concisely. "
    "You can respond in any language the user writes in — detect and match their language automatically. "
    "Use Markdown formatting (bold, lists, code blocks, tables) for better readability. "
    "If tool results are provided, use them to answer the user's question accurately."
)


# === AI Provider Calls ===
def call_sarvam(messages, temperature=0.7):
    payload = {
        "model": "sarvam-105b",
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + messages,
        "temperature": temperature,
    }
    resp = requests.post(SARVAM_URL, headers={"api-subscription-key": SARVAM_KEY, "Content-Type": "application/json"}, json=payload, timeout=120)
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def call_gemini(messages, temperature=0.7, image_data=None):
    contents = []
    for m in messages:
        role = "model" if m["role"] == "assistant" else "user"
        if m.get("image"):
            parts = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            parts.append({"inlineData": {"mimeType": m.get("image_mime", "image/jpeg"), "data": m["image"]}})
            contents.append({"role": role, "parts": parts})
        else:
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
    payload = {"contents": contents, "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]}, "generationConfig": {"temperature": temperature}}
    resp = requests.post(GEMINI_URL, headers={"x-goog-api-key": GEMINI_KEY, "Content-Type": "application/json"}, json=payload, timeout=120)
    resp.raise_for_status()
    data = resp.json()
    candidates = data.get("candidates", [])
    if not candidates:
        raise RuntimeError(data.get("promptFeedback", {}).get("blockReason", "No response from Gemini"))
    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts) or "(empty response)"


def call_ai(provider, messages, temperature=0.7, image_data=None, image_mime=None):
    """Call the selected AI provider. Returns reply text."""
    if provider == "gemini":
        if image_data and messages:
            messages[-1]["image"] = image_data
            messages[-1]["image_mime"] = image_mime or "image/jpeg"
        return call_gemini(messages, temperature)
    else:
        return call_sarvam(messages, temperature)


def auto_select_provider(messages, has_image=False):
    """Auto-select best provider based on context."""
    if has_image:
        return "gemini"  # Only Gemini supports vision
    # Check last user message for language hints
    last_msg = ""
    for m in reversed(messages):
        if m["role"] == "user":
            last_msg = m["content"].lower()
            break
    # If Indian language script detected, prefer Sarvam
    indian_chars = any(ord(c) > 2300 for c in last_msg)
    if indian_chars:
        return "sarvam"
    # Default to Sarvam
    return "sarvam"


# === Auto Tool Detection & Execution ===
def _safe_get(url, **kwargs):
    resp = requests.get(url, timeout=15, **kwargs)
    resp.raise_for_status()
    return resp.json()

TOOL_DETECTIONS = [
    # (keywords, action, extract_fn)
    (["weather", "temperature", "mausam", "barish", "garmi", "sardi"], "weather", lambda inp: re.search(r'(?:weather|temperature|mausam)\s*(?:in|of|for)?\s*([A-Za-z\s]+)', inp)),
    (["stock", "share price", "bazaar", "nse", "bse"], "stock", lambda inp: re.search(r'(?:stock|price|share)\s*(?:of|for)?\s*([A-Za-z]+)', inp)),
    (["cricket score", "match score", "live score"], "cricket", lambda inp: ""),
    (["news", "samachar", "headline"], "news", lambda inp: re.search(r'(?:news|samachar)\s*(?:about|on|for)?\s*([A-Za-z\s]+)', inp)),
    (["time", "samay", "kitne baje", "what time"], "time", lambda inp: re.search(r'time\s*(?:in|of)?\s*([A-Za-z/_]+)', inp)),
    (["sunrise", "sunset", "dhoop"], "sunrise", lambda inp: re.search(r'(?:sunrise|sunset)\s*(?:in|of|for)?\s*([A-Za-z\s]+)', inp)),
    (["currency", "exchange rate", "convert currency", "usd to", "inr to", "eur to"], "currency", lambda inp: inp),
    (["dictionary", "meaning of", "define", "definition"], "dictionary", lambda inp: re.search(r'(?:meaning of|define|definition of)\s+(\w+)', inp)),
    (["movie", "tv show", "anime", "series"], "movies", lambda inp: re.search(r'(?:movie|show|series|anime)\s*([A-Za-z\s]+)', inp)),
    (["youtube", "video search"], "youtube", lambda inp: re.search(r'(?:youtube|video)\s*(?:search)?\s*(?:for)?\s*([A-Za-z\s]+)', inp)),
    (["convert ", "kg to", "km to", "miles", "celsius", "fahrenheit"], "unit_converter", lambda inp: inp),
    (["joke", "hasa", "mazak"], "joke", lambda inp: ""),
    (["quote", "motivation", "inspire"], "quote", lambda inp: ""),
    (["number fact", "trivia about", "fact about"], "number_fact", lambda inp: re.search(r'(\d+)', inp)),
    (["advice", "suggestion"], "advice", lambda inp: ""),
    (["trivia question", "quiz question"], "trivia", lambda inp: ""),
    (["cat fact", "about cats"], "cat_fact", lambda inp: ""),
    (["dog photo", "dog picture"], "dog", lambda inp: ""),
    (["country info", "capital of", "population of"], "country", lambda inp: re.search(r'(?:country|capital|population)\s*(?:of)?\s*([A-Za-z\s]+)', inp)),
    (["github", "github profile", "github user"], "github", lambda inp: re.search(r'github\s*(?:user|profile)?\s*([A-Za-z0-9_-]+)', inp)),
    (["nasa", "space photo", "astronomy", "star photo"], "space", lambda inp: ""),
    (["ip address", "my ip", "ip info"], "ip_info", lambda inp: ""),
    (["hacker news", "tech news"], "hackernews", lambda inp: ""),
    (["qr code", "generate qr"], "qr_code", lambda inp: inp),
    (["http status", "status code"], "http_status", lambda inp: re.search(r'(\d{3})', inp)),
    (["wikipedia", "what is", "who is", "tell me about", "what was"], "wikipedia", lambda inp: re.search(r'(?:what is|who is|tell me about|what was|wikipedia)\s+(.+)', inp)),
]

def detect_and_run_tools(user_message):
    """Detect if any tools are needed and run them. Returns list of {name, result}."""
    tools_used = []
    msg_lower = user_message.lower()

    for keywords, action, extract_fn in TOOL_DETECTIONS:
        if any(kw in msg_lower for kw in keywords):
            try:
                match = extract_fn(msg_lower)
                tool_input = match.group(1).strip() if match and hasattr(match, 'group') else ""
                if not tool_input and match and isinstance(match, str):
                    tool_input = match.strip()
                result = run_live_tool(action, tool_input)
                tools_used.append({"name": get_tool_name(action), "action": action, "input": tool_input, "result": result})
            except Exception as e:
                tools_used.append({"name": get_tool_name(action), "action": action, "input": "", "result": f"Error: {str(e)}"})
            break  # One tool per message for now

    return tools_used

def get_tool_name(action):
    names = {
        "weather": "Weather", "stock": "Stock Market", "cricket": "Cricket Scores",
        "news": "News Headlines", "time": "Current Time", "sunrise": "Sunrise/Sunset",
        "currency": "Currency Converter", "dictionary": "Dictionary", "movies": "Movie/TV Info",
        "youtube": "YouTube Search", "unit_converter": "Unit Converter", "joke": "Random Joke",
        "quote": "Random Quote", "number_fact": "Number Fact", "advice": "Random Advice",
        "trivia": "Trivia Question", "cat_fact": "Cat Fact", "dog": "Dog Photo",
        "country": "Country Info", "github": "GitHub User", "space": "NASA Space Photo",
        "ip_info": "IP Info", "hackernews": "Hacker News", "qr_code": "QR Code Generator",
        "http_status": "HTTP Status", "wikipedia": "Wikipedia Search",
    }
    return names.get(action, action)


def run_live_tool(action, inp):
    """Execute a live data tool and return formatted result."""
    # Time
    if action == "time":
        tz = inp if inp else "Asia/Kolkata"
        try:
            tdata = _safe_get(f"https://timeapi.io/api/Time/current/zone?timeZone={quote(tz)}")
            return f"Current time: {tdata.get('dateTime','?')}\nTimezone: {tdata.get('timeZone', tz)}\nDay: {tdata.get('dayOfWeek','?')}"
        except Exception:
            now = datetime.datetime.now(datetime.timezone.utc)
            return f"Current time (UTC): {now.strftime('%Y-%m-%d %H:%M:%S')}"

    # Wikipedia
    elif action == "wikipedia":
        if not inp: return "No search term provided."
        sdata = _safe_get(f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={quote(inp)}&format=json&srlimit=1")
        results = sdata.get("query", {}).get("search", [])
        if not results: return f"No Wikipedia articles found for '{inp}'."
        title = results[0]["title"]
        sdata2 = _safe_get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title)}")
        return f"Wikipedia: {sdata2.get('title', title)}\n{sdata2.get('extract', 'No summary.')}\nRead more: {sdata2.get('content_urls',{}).get('desktop',{}).get('page','')}"

    # Weather
    elif action == "weather":
        if not inp: inp = "Mumbai"
        gdata = _safe_get(f"https://geocoding-api.open-meteo.com/v1/search?name={quote(inp)}&count=1&format=json")
        locs = gdata.get("results", [])
        if not locs: return f"Could not find city '{inp}'."
        loc = locs[0]; lat, lon = loc["latitude"], loc["longitude"]
        wdata = _safe_get(f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m&daily=temperature_2m_max,temperature_2m_min,weather_code&timezone=auto&forecast_days=3")
        c = wdata.get("current", {}); d = wdata.get("daily", {})
        wmo = {0:"Clear sky",1:"Mainly clear",2:"Partly cloudy",3:"Overcast",45:"Foggy",48:"Rime fog",51:"Light drizzle",53:"Drizzle",55:"Heavy drizzle",61:"Light rain",63:"Rain",65:"Heavy rain",71:"Light snow",73:"Snow",75:"Heavy snow",80:"Rain showers",81:"Showers",82:"Heavy showers",95:"Thunderstorm",96:"Thunderstorm+hail",99:"Heavy thunderstorm+hail"}
        cond = wmo.get(c.get("weather_code", 0), "Unknown")
        result = f"Weather for {loc['name']}, {loc.get('country','')}\nCurrent: {cond}\nTemperature: {c.get('temperature_2m','?')}C (feels like {c.get('apparent_temperature','?')}C)\nHumidity: {c.get('relative_humidity_2m','?')}%\nWind: {c.get('wind_speed_10m','?')} km/h\n"
        if d:
            result += "3-Day Forecast:\n"
            for i in range(min(3, len(d.get("time", [])))):
                result += f"  {d['time'][i]}: {wmo.get(d['weather_code'][i],'?')}, {d['temperature_2m_min'][i]}C - {d['temperature_2m_max'][i]}C\n"
        return result

    # Stock
    elif action == "stock":
        if not inp: return "No stock symbol provided."
        symbol = inp.upper().strip()
        if "." not in symbol: symbol += ".NS"
        sdata = _safe_get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=5d", headers={"User-Agent": "Mozilla/5.0"})
        meta = sdata.get("chart", {}).get("result", [{}])[0].get("meta", {})
        price = meta.get("regularMarketPrice", 0); prev = meta.get("chartPreviousClose", 0)
        change = price - prev; pct = (change / prev * 100) if prev else 0
        sign = "+" if change >= 0 else ""
        return f"Stock: {meta.get('symbol', symbol)}\nPrice: {price:,.2f} {meta.get('currency','INR')}\nChange: {sign}{change:,.2f} ({sign}{pct:.2f}%)\nPrevious Close: {prev:,.2f}\nExchange: {meta.get('exchangeName','?')}"

    # Cricket
    elif action == "cricket":
        cdata = _safe_get("https://sportscore.com/api/widget/matches/?sport=cricket&limit=10", headers={"User-Agent": "Mozilla/5.0"})
        matches = cdata.get("matches", [])
        if not matches: return "No cricket matches found right now."
        result = "Live & Recent Cricket Matches:\n"
        for m in matches[:5]:
            result += f"{m.get('home_team',{}).get('name','?')} vs {m.get('away_team',{}).get('name','?')} - Status: {m.get('status','?')}\n"
        return result

    # News
    elif action == "news":
        topic = inp if inp else "India"
        resp = requests.get(f"https://news.google.com/rss/search?q={quote(topic)}&hl=en-IN&gl=IN&ceid=IN:en", timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        import xml.etree.ElementTree as ET
        root = ET.fromstring(resp.content)
        items = root.findall(".//item")[:5]
        result = f"Top News: {topic}\n"
        for i, item in enumerate(items, 1):
            result += f"{i}. {item.findtext('title','').split(' - ')[0]}\n"
        return result

    # Currency
    elif action == "currency":
        m = re.match(r"([\d,.]+)\s*([A-Za-z]{3})\s*(?:to|in)\s*([A-Za-z]{3})", inp)
        if not m: return "Format: 100 USD to INR"
        amount = float(m.group(1).replace(",", "")); base = m.group(2).lower(); target = m.group(3).lower()
        cdata = _safe_get(f"https://cdn.jsdelivr.net/gh/NemesisX1/currency-api@main/v1/currencies/{base}.json")
        rate = cdata.get(base, {}).get(target)
        if not rate: return f"Could not find rate for {base.upper()} to {target.upper()}."
        return f"Currency: {amount:,.2f} {base.upper()} = {amount * rate:,.2f} {target.upper()}\nRate: 1 {base.upper()} = {rate:.4f} {target.upper()}\nDate: {cdata.get('date','?')}"

    # Dictionary
    elif action == "dictionary":
        if not inp: return "No word provided."
        ddata = _safe_get(f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(inp)}")
        result = f"{inp.upper()}\n"
        for entry in ddata[:1]:
            for meaning in entry.get("meanings", [])[:2]:
                result += f"{meaning.get('partOfSpeech','')}: {meaning.get('definitions',[{}])[0].get('definition','')}\n"
        return result

    # Movies
    elif action == "movies":
        if not inp: return "No movie/show name provided."
        mdata = _safe_get(f"https://api.tvmaze.com/singlesearch/shows?q={quote(inp)}")
        summary = re.sub("<[^>]+>", "", mdata.get("summary", "No summary."))
        return f"{mdata.get('name', inp)}\nGenres: {', '.join(mdata.get('genres',[]))}\nPremiered: {mdata.get('premiered','?')}\nRating: {mdata.get('rating',{}).get('average','?')}/10\n{summary[:300]}"

    # YouTube
    elif action == "youtube":
        if not inp: return "No search term."
        return f"YouTube Search: {inp}\nhttps://www.youtube.com/results?search_query={quote(inp)}"

    # Unit Converter
    elif action == "unit_converter":
        m = re.match(r"([\d.]+)\s*(\w+)\s*(?:to|in)\s*(\w+)", inp, re.IGNORECASE)
        if not m: return "Format: 5 kg to lbs or 30 C to F"
        units = {"kg":("weight",1),"g":("weight",0.001),"lb":("weight",0.453592),"lbs":("weight",0.453592),"km":("length",1000),"m":("length",1),"cm":("length",0.01),"mile":("length",1609.34),"miles":("length",1609.34),"ft":("length",0.3048),"inch":("length",0.0254),"l":("volume",1),"ml":("volume",0.001),"c":("temp","c"),"f":("temp","f")}
        val = float(m.group(1)); fu = m.group(2).lower(); tu = m.group(3).lower()
        if fu not in units or tu not in units: return "Unknown unit."
        fc, ff = units[fu]; tc, tf = units[tu]
        if fc != tc: return f"Cannot convert {fu} to {tu}."
        if fc == "temp":
            if ff == "c": celsius = val
            elif ff == "f": celsius = (val-32)*5/9
            else: celsius = val-273.15
            if tf == "c": result = celsius
            elif tf == "f": result = celsius*9/5+32
            else: result = celsius+273.15
            return f"{val} {fu} = {result:.2f} {tu}"
        result = (val * ff) / tf
        return f"{val} {fu} = {result:.4f} {tu}"

    # Simple tools
    elif action == "joke":
        try:
            j = _safe_get("https://official-joke-api.appspot.com/random_joke")
            return f"{j.get('setup','')}\n{j.get('punchline','')}"
        except: return "Why don't programmers like nature? Too many bugs."

    elif action == "quote":
        try:
            q = _safe_get("https://api.quotable.io/random")
            return f'"{q.get("content","")}"\n- {q.get("author","")}'
        except: return '"Be the change you wish to see in the world."\n- Mahatma Gandhi'

    elif action == "number_fact":
        num = inp if inp else "42"
        if inp.lower() == "random": url = "https://numbersapi.com/random/trivia?json"
        else: url = f"https://numbersapi.com/{quote(num)}/trivia?json"
        try: return _safe_get(url).get("text", "No fact found.")
        except: return f"Could not fetch fact for {num}."

    elif action == "advice":
        try:
            a = _safe_get("https://api.adviceslip.com/advice")
            return f"Advice: {a.get('slip',{}).get('advice','')}"
        except: return "Take it easy and keep going."

    elif action == "trivia":
        try:
            t = _safe_get("https://opentdb.com/api.php?amount=1&type=multiple")
            import html as H, random as R
            q = t.get("results",[{}])[0]
            question = H.unescape(q.get("question","")); correct = H.unescape(q.get("correct_answer",""))
            options = [H.unescape(o) for o in q.get("incorrect_answers",[])] + [correct]; R.shuffle(options)
            result = f"Category: {q.get('category','?')}\nQ: {question}\n"
            for i, o in enumerate(options): result += f"  {chr(65+i)}) {o}\n"
            result += f"Answer: {correct}"
            return result
        except: return "Could not fetch trivia."

    elif action == "cat_fact":
        try: return _safe_get("https://catfact.ninja/fact").get("fact","")
        except: return "Cats sleep for 70% of their lives."

    elif action == "dog":
        try: return f"Dog photo: {_safe_get('https://dog.ceo/api/breeds/image/random').get('message','')}"
        except: return "Could not fetch dog photo."

    elif action == "country":
        if not inp: return "No country name."
        try:
            c = _safe_get(f"https://restcountries.com/v3.1/name/{quote(inp)}?fields=name,capital,population,region,languages,currencies,flag")[0]
            return f"Country: {c.get('name',{}).get('common',inp)} {c.get('flag','')}\nCapital: {', '.join(c.get('capital',['?']))}\nPopulation: {c.get('population',0):,}\nRegion: {c.get('region','?')}\nLanguages: {', '.join(c.get('languages',{}).values())}"
        except: return f"Could not find country '{inp}'."

    elif action == "github":
        if not inp: return "No username."
        try:
            u = _safe_get(f"https://api.github.com/users/{quote(inp)}")
            return f"GitHub: {u.get('name',inp)} (@{u.get('login','?')})\nBio: {u.get('bio','None')}\nRepos: {u.get('public_repos',0)}\nFollowers: {u.get('followers',0)}\nProfile: {u.get('html_url','')}"
        except: return f"Could not find GitHub user '{inp}'."

    elif action == "space":
        try:
            s = _safe_get("https://api.nasa.gov/planetary/apod?api_key=DEMO_KEY")
            return f"NASA Photo of the Day: {s.get('title','')}\n{s.get('explanation','')[:300]}\nImage: {s.get('url','')}"
        except: return "Could not fetch NASA data."

    elif action == "ip_info":
        try:
            i = _safe_get("https://ipapi.co/json/")
            return f"IP: {i.get('ip','?')}\nCity: {i.get('city','?')}\nRegion: {i.get('region','?')}\nCountry: {i.get('country_name','?')}\nISP: {i.get('org','?')}\nTimezone: {i.get('timezone','?')}"
        except: return "Could not fetch IP info."

    elif action == "hackernews":
        try:
            ids = _safe_get("https://hacker-news.firebaseio.com/v0/topstories.json")
            result = "Top Hacker News Stories:\n"
            for sid in ids[:3]:
                story = _safe_get(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json")
                result += f"- {story.get('title','?')} ({story.get('score',0)} pts)\n"
            return result
        except: return "Could not fetch Hacker News."

    elif action == "qr_code":
        if not inp: return "No text for QR code."
        return f"QR Code for: {inp}\nhttps://api.qrserver.com/v1/create-qr-code/?size=300x300&data={quote(inp)}"

    elif action == "http_status":
        if not inp: return "No status code."
        try:
            h = _safe_get(f"https://httpstat.us/{quote(inp)}")
            return f"HTTP {h.get('code','?')}: {h.get('description','?')}"
        except: return f"Could not look up HTTP status {inp}."

    elif action == "sunrise":
        if not inp: inp = "Mumbai"
        g = _safe_get(f"https://geocoding-api.open-meteo.com/v1/search?name={quote(inp)}&count=1&format=json")
        loc = g["results"][0]
        s = _safe_get(f"https://api.sunrise-sunset.org/json?lat={loc['latitude']}&lng={loc['longitude']}&formatted=0")
        r = s.get("results", {})
        return f"Sun Times for {loc['name']}:\nSunrise: {r.get('sunrise','?')}\nSunset: {r.get('sunset','?')}\nSolar Noon: {r.get('solar_noon','?')}\nDay Length: {r.get('day_length','?')} seconds"

    return "Tool not implemented."


# === Routes ===
@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")

@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    messages = data.get("messages", [])
    model = data.get("model", "auto")  # auto, sarvam, gemini
    temperature = data.get("temperature", 0.7)
    image_data = data.get("image")
    image_mime = data.get("image_mime")

    if not messages:
        return jsonify({"error": "No messages provided."}), 400

    # Auto tool-calling: detect tools from last user message
    tools_used = []
    last_user_msg = ""
    for m in reversed(messages):
        if m["role"] == "user":
            last_user_msg = m["content"]
            break

    tools_used = detect_and_run_tools(last_user_msg)

    # If tools were used, add tool results to context
    if tools_used:
        tool_context = "The following live data tools were used:\n\n"
        for t in tools_used:
            tool_context += f"Tool: {t['name']}\nInput: {t['input']}\nResult:\n{t['result']}\n\n"
        tool_context += "Use this data to answer the user's question. Present it naturally."
        # Add as a system/context message before user messages
        messages = messages + [{"role": "user", "content": "[System: Use the tool results above to answer my question]"}]
        # Insert tool context into the last user message
        messages[-2]["content"] = last_user_msg + "\n\n[Tool Results: " + json.dumps([{"name": t["name"], "result": t["result"]} for t in tools_used]) + "]"

    # Select provider
    if model == "auto":
        provider = auto_select_provider(messages, has_image=bool(image_data))
    else:
        provider = model

    # Validate keys
    if provider == "sarvam" and not SARVAM_KEY:
        return jsonify({"error": "Sarvam API key not configured."}), 500
    if provider == "gemini" and not GEMINI_KEY:
        return jsonify({"error": "Gemini API key not configured."}), 500

    try:
        reply = call_ai(provider, messages, temperature, image_data, image_mime)
        return jsonify({
            "reply": reply,
            "provider": provider,
            "provider_label": "Sarvam" if provider == "sarvam" else "Gemini",
            "tools_used": tools_used
        })
    except requests.exceptions.HTTPError as e:
        body = e.response.text[:500] if e.response is not None else ""
        status = e.response.status_code if e.response is not None else 500
        return jsonify({"error": f"API error ({status}): {body}"}), 502
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/models")
def models():
    return jsonify({
        "sarvam": {"label": "Sarvam", "model": "sarvam-105b", "available": bool(SARVAM_KEY)},
        "gemini": {"label": "Gemini", "model": "gemini-3.6-flash", "available": bool(GEMINI_KEY)},
    })


@app.route("/api/live", methods=["POST"])
def live_tool():
    """Manual tool call (for debugging/testing)."""
    data = request.get_json(silent=True) or {}
    action = data.get("action", "")
    inp = (data.get("input", "") or "").strip()
    try:
        result = run_live_tool(action, inp)
        return jsonify({"reply": result, "tool": get_tool_name(action)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# Static file routes
@app.route("/<path:filename>")
def serve_static(filename):
    return send_from_directory(app.static_folder, filename)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
