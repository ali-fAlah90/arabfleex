import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, BotCommand
import subprocess
import os
import time
import requests
import re
import json
import threading
import queue
import shutil
import urllib3
import random
from urllib.parse import urlparse, unquote
from requests_toolbelt import MultipartEncoder, MultipartEncoderMonitor

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

# تجاهل تحذيرات الـ SSL
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- رقم الإصدار ---
VERSION = "14.1.0 (Dynamic Keys Update)"

# --- الإعدادات الخاصة بيك ---
TOKEN = "8888154300:AAF8Ec1xJ27xKyjXDvxOG6kRFC0rQt8aKXY"
ADMIN_CHAT_ID = 1013251619

CONFIG_FILE = "api_keys_config.json"

DEFAULT_KEYS = {
    "LARHU_API_KEY": "863rrqmdzm6sb4k4xwv",
    "ABSTREAM_API_KEY": "1855r1beof65n58tyjyd",
    "UQLOAD_API_KEY": "153575o0rq6i3fpjrqqbiz",
    "VIDMOLY_API_KEY": "613979bpr8w0ktgk2qq9pl",
    "VIDARA_API_KEY": "cf4a3701c18ed1d4e044ee4c116ecdad3c95de9d3e2e09ec6210512851109573",
    "ONECLOUD_API_KEY": "HpZFGCVRWlaMGLybm2SqyIkjW8AilubITKtLLXrleqjZCWuxHzTcooY3IwCC8fXZ",
    "GOFILE_TOKEN": "cx4wR4PUzr9z8QhC1KySejOaq9obdoSQ",
    "VK_ACCESS_TOKEN": "vk1.a._jd7hQ2JExSqiXa87k8xEsb1EBkBUi4am0HIwMACqafuqpUZVC_KhUj-RrZRKDK4BNnFIkblwgZ0G-5jc41HzleTWTXO_dMRX6steQpiV-gPJgyhVrSEHi2Uu1OSXXjSr2jE858IJhKHJJY9tfoM5oaZ_qdjWE92zCBylXb1Tm_NqzVKsd3zK_8jWj14Mc6463-3Cs8jn8maizzzQY1jcQ"
}

def load_config():
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "w") as f:
            json.dump(DEFAULT_KEYS, f, indent=4)
        return DEFAULT_KEYS.copy()
    try:
        with open(CONFIG_FILE, "r") as f:
            data = json.load(f)
            # إضافة أي مفاتيح جديدة للكونفج لو لم تكن موجودة
            updated = False
            for k, v in DEFAULT_KEYS.items():
                if k not in data:
                    data[k] = v
                    updated = True
            if updated:
                with open(CONFIG_FILE, "w") as f_update:
                    json.dump(data, f_update, indent=4)
            return data
    except Exception:
        return DEFAULT_KEYS.copy()

def save_config(config_data):
    with open(CONFIG_FILE, "w") as f:
        json.dump(config_data, f, indent=4)

# تحميل المفاتيح في الذاكرة
bot_config = load_config()

# --- الدومينات (ثابتة لا تتغير عادة) ---
LARHU_DOMAIN = "larhu.website"
ABSTREAM_DOMAIN = "abstream.to"
UQLOAD_DOMAIN = "uqload.is"
VIDMOLY_DOMAIN = "vidmoly.me"
VIDARA_DOMAIN = "vidara.to"
VIDARA_API_DOMAIN = "api.vidara.so"
ONECLOUD_DOMAIN = "1cloudfile.com"
ONECLOUD_ACCOUNT_ID = "128144"
GOFILE_ACCOUNT_ID = "b5184479-1587-46a6-b25d-8414ff17a4a2"
# ---------------------------

bot = telebot.TeleBot(TOKEN)
active_tasks = {}
upload_selections = {}
failed_uploads = {}
processed_messages = set()
task_queue = queue.Queue()
merge_sessions = {}
batch_sessions = {}

COMMON_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'

# ==========================================
# وظائف الخلفية (Background Workers)
# ==========================================
def worker():
    while True:
        task = task_queue.get()
        if task is None:
            break
        try:
            if task.get('type') == 'upload_only':
                upload_only_logic(task['chat_id'], task['msg_id'], task['task_id'])
            elif task.get('type') == 'merge':
                merge_process_logic(task['links'], task['chat_id'], task['msg_id'], task['servers'], task.get('custom_name'))
            else:
                process_logic(task['url'], task['chat_id'], task['msg_id'], task['servers'], task.get('custom_name'))
        except Exception as e:
            print(f"Error in queue task: {e}")
        finally:
            task_queue.task_done()

threading.Thread(target=worker, daemon=True).start()

def auto_cleanup():
    while True:
        try:
            now = time.time()
            for filename in os.listdir('.'):
                if filename.startswith(("video_", "out_", "err_", "merge_", "concat_")):
                    filepath = os.path.join('.', filename)
                    if os.path.isfile(filepath) and os.stat(filepath).st_mtime < now - (12 * 3600):
                        try:
                            os.remove(filepath)
                        except Exception:
                            pass
        except Exception:
            pass
        time.sleep(3600)

threading.Thread(target=auto_cleanup, daemon=True).start()

# ==========================================
# دوال المساعدة للـ UI
# ==========================================
def make_bar(percent):
    p = min(100, max(0, int(percent)))
    filled = p // 10
    empty = 10 - filled
    return "█" * filled + "░" * empty

def format_size(bytes):
    for unit in ['B', 'KB', 'MB', 'GB']:
        if bytes < 1024.0:
            return f"{bytes:.2f} {unit}"
        bytes /= 1024.0

def format_time(seconds):
    mins, secs = divmod(int(seconds), 60)
    return f"{mins:02d}:{secs:02d}"

def get_cancel_keyboard(task_id):
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("❌ إلغاء العملية", callback_data=f"cancel_{task_id}"))
    return markup

def safe_error_text(text):
    """تنظيف النص من أي رموز قد تكسر الماركدون"""
    return str(text).replace('`', '').replace('*', '').replace('_', '').replace('[', '').replace(']', '')

@bot.callback_query_handler(func=lambda call: call.data.startswith('cancel_'))
def cancel_task(call):
    task_id = call.data.replace('cancel_', '')
    if task_id in active_tasks:
        active_tasks[task_id]['cancel'] = True
        p = active_tasks[task_id].get('process')
        if p:
            try:
                p.terminate()
            except Exception:
                pass
        bot.answer_callback_query(call.id, "🛑 جاري إيقاف العملية فوراً...")
    else:
        bot.answer_callback_query(call.id, "⚠️ العملية انتهت أو لم تبدأ بعد.")

def safe_edit(bot_instance, chat_id, message_id, text, reply_markup=None):
    try:
        bot_instance.edit_message_text(text, chat_id=chat_id, message_id=message_id, reply_markup=reply_markup, parse_mode="Markdown")
    except Exception:
        pass

# ==========================================
# الأوامر الأساسية والإدارية ومفاتيح الـ API
# ==========================================
@bot.message_handler(commands=['start'])
def start(message):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    welcome_text = f"""🤖 *مرحباً بك في بوت Arab Fleex الاحترافي!*

✨ *مميزات البوت:*
• 📥 *سحب شامل:* يدعم أي رابط مباشر ومواقع المشاهدة.
• ⚡ *سحب ورفع مباشر:* يتم سحب الملف ورفعه فوراً.
• ☁️ *رفع متوازي:* الرفع على عدة سيرفرات في نفس الوقت.
• 🧩 *دمج الفيديوهات:* دمج عدة أجزاء في فيديو واحد.
• 📦 *نظام الباتش المحسن:* سحب ورفع مواسم كاملة بسلاسة تامة.

📋 *الأوامر المتاحة:*
🔹 `/batch` - رفع كذا حلقة مسلسل دفعة واحدة (باتش).
🔹 `/merge` - لدمج عدة أجزاء في فيديو واحد.
🔹 `/stats` - حالة السيرفر.
🔹 `/check` - فحص الاتصال بسيرفرات الرفع.
🔹 `/queue` - عرض الفيديوهات المنتظرة.
🔹 `/keys` - **[جديد] إدارة وتغيير مفاتيح الـ API**.
🔹 `/clearqueue` - مسح الطابور.
🔹 `/clean` - تنظيف يدوي للملفات المؤقتة.

📦 *الإصدار الحالي:* `{VERSION}`"""
    bot.reply_to(message, welcome_text, parse_mode="Markdown")

# --- نظام إدارة مفاتيح الـ API من خلال البوت ---
@bot.message_handler(commands=['keys'])
def manage_keys_cmd(message):
    if message.chat.id != ADMIN_CHAT_ID: return
    markup = InlineKeyboardMarkup(row_width=2)
    buttons = [
        InlineKeyboardButton("🔑 Vidmoly", callback_data="changekey_VIDMOLY_API_KEY"),
        InlineKeyboardButton("🔑 Uqload", callback_data="changekey_UQLOAD_API_KEY"),
        InlineKeyboardButton("🔑 Abstream", callback_data="changekey_ABSTREAM_API_KEY"),
        InlineKeyboardButton("🔑 Larhu", callback_data="changekey_LARHU_API_KEY"),
        InlineKeyboardButton("🔑 Vidara", callback_data="changekey_VIDARA_API_KEY"),
        InlineKeyboardButton("🔑 GoFile", callback_data="changekey_GOFILE_TOKEN"),
        InlineKeyboardButton("🔑 VK Token", callback_data="changekey_VK_ACCESS_TOKEN"),
        InlineKeyboardButton("🔑 OneCloud", callback_data="changekey_ONECLOUD_API_KEY")
    ]
    markup.add(*buttons)
    bot.reply_to(message, "⚙️ *لوحة إدارة مفاتيح الـ API*\n\nاختر السيرفر الذي تريد تغيير مفتاحه. التغيير يطبق فوراً ويُحفظ دائماً:", reply_markup=markup, parse_mode="Markdown")

@bot.callback_query_handler(func=lambda call: call.data.startswith('changekey_'))
def handle_change_key_callback(call):
    key_name = call.data.replace('changekey_', '')
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, f"📝 الرجاء إرسال مفتاح API الجديد لسيرفر `{key_name.split('_')[0]}` الآن:\n\n_(أو أرسل /cancel للإلغاء)_", parse_mode="Markdown")
    bot.register_next_step_handler(msg, process_new_key, key_name)

def process_new_key(message, key_name):
    if message.text == '/cancel':
        bot.reply_to(message, "🛑 تم إلغاء تغيير المفتاح.")
        return
    new_key = message.text.strip()
    bot_config[key_name] = new_key
    save_config(bot_config)
    bot.reply_to(message, f"✅ تم حفظ المفتاح الجديد لـ `{key_name.split('_')[0]}` بنجاح وتفعيله فوراً!", parse_mode="Markdown")

@bot.message_handler(commands=['stats'])
def stats_cmd(message):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    if not HAS_PSUTIL:
        bot.reply_to(message, "⚠️ ميزة الإحصائيات غير مفعلة. برجاء تثبيت المكتبة عبر `pip install psutil`", parse_mode="Markdown")
        return
    total, used, free = shutil.disk_usage("/")
    ram = psutil.virtual_memory()
    cpu = psutil.cpu_percent(interval=1)
    txt = f"🖥️ *حالة السيرفر:*\n\n💽 *المساحة:* `{format_size(free)}` متاحة / `{format_size(total)}`\n🧠 *الرام:* `{ram.percent}%` مستهلك\n⚙️ *المعالج:* `{cpu}%` مستهلك\n⏳ *مهام الطابور:* `{task_queue.qsize()}` مهمة"
    bot.reply_to(message, txt, parse_mode="Markdown")

@bot.message_handler(commands=['check'])
def check_servers(message):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    msg = bot.reply_to(message, "🔍 *جاري فحص السيرفرات بالاعتماد على المفاتيح الحالية...*", parse_mode="Markdown")
    txt = f"📊 *تقرير السيرفرات ({VERSION}):*\n\n"
    # استخدام المفاتيح من ملف الـ Config
    servers_to_check = [
        ("Abstream", ABSTREAM_DOMAIN, bot_config["ABSTREAM_API_KEY"], "🟢"),
        ("Larhu", LARHU_DOMAIN, bot_config["LARHU_API_KEY"], "🟠"),
        ("Uqload", UQLOAD_DOMAIN, bot_config["UQLOAD_API_KEY"], "🔵"),
        ("Vidmoly", VIDMOLY_DOMAIN, bot_config["VIDMOLY_API_KEY"], "🟣"),
        ("Vidara", VIDARA_API_DOMAIN, bot_config["VIDARA_API_KEY"], "🟡"),
    ]
    headers = {'User-Agent': COMMON_USER_AGENT, 'Accept': 'application/json'}
    for name, dom, key, emj in servers_to_check:
        try:
            if name in ["Vidara"]:
                r = requests.get(f"https://{dom}/", headers=headers, timeout=15, verify=False)
                if r.status_code in [200, 301, 302, 403, 404]:
                    txt += f"{emj} *{name}:* متصل\n"
                else:
                    txt += f"{emj} *{name}:* 🔴 خطأ (كود: {r.status_code})\n"
            else:
                r = requests.get(f"https://{dom}/api/upload/server?key={key}", headers=headers, timeout=15, verify=False)
                if r.status_code == 200:
                    txt += f"{emj} *{name}:* متصل\n"
                else:
                    txt += f"{emj} *{name}:* 🔴 خطأ (كود: {r.status_code})\n"
        except Exception:
            txt += f"{emj} *{name}:* 🔴 فشل الاتصال\n"

    try:
        r = requests.get('https://api.gofile.io/servers', timeout=10)
        if r.status_code == 200 and r.json().get('status') == 'ok':
            txt += f"🌐 *GoFile:* متصل\n"
        else:
            txt += f"🌐 *GoFile:* 🔴 خطأ (كود: {r.status_code})\n"
    except Exception:
        txt += f"🌐 *GoFile:* 🔴 فشل الاتصال\n"
        
    try:
        vk_r = requests.post("https://api.vk.com/method/users.get", data={"access_token": bot_config["VK_ACCESS_TOKEN"], "v": "5.199"}, timeout=10).json()
        if "response" in vk_r:
            txt += f"📘 *VK:* متصل ✅\n"
        else:
            txt += f"📘 *VK:* 🔴 خطأ ({vk_r.get('error', {}).get('error_msg')})\n"
    except Exception:
         txt += f"📘 *VK:* 🔴 فشل الاتصال\n"

    safe_edit(bot, message.chat.id, msg.message_id, txt)

@bot.message_handler(commands=['queue', 'clearqueue', 'clean'])
def manage_queue_and_clean(message):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    cmd = message.text.split()[0].lower()

    if cmd == '/queue':
        q_list = list(task_queue.queue)
        if not q_list:
            bot.reply_to(message, "الطابور فارغ حالياً. ✅")
            return
        txt = f"🚦 *مهام الطابور الحالية ({len(q_list)}):*\n\n"
        for i, task in enumerate(q_list, 1):
            if task.get('type') == 'merge':
                txt += f"{i}. `دمج {len(task['links'])} مقاطع`\n"
            else:
                try:
                    name = unquote(urlparse(task.get('url', '')).path.split('/')[-1]) or "رابط غير معروف"
                except Exception:
                    name = "رابط غير معروف"
                show_name = task.get('custom_name') or name
                txt += f"{i}. `{show_name[:40]}`\n"
        bot.reply_to(message, txt, parse_mode="Markdown")

    elif cmd == '/clearqueue':
        count = task_queue.qsize()
        with task_queue.mutex:
            task_queue.queue.clear()
        bot.reply_to(message, f"🗑️ *تم تفريغ الطابور!*\nتم حذف `{count}` مهمة كانت قيد الانتظار بنجاح.", parse_mode="Markdown")

    elif cmd == '/clean':
        count = 0
        msg = bot.reply_to(message, "🧹 *جاري فحص ومسح الملفات المؤقتة...*", parse_mode="Markdown")
        for filename in os.listdir('.'):
            if filename.startswith(("video_", "out_", "err_", "merge_", "concat_")):
                try:
                    os.remove(filename)
                    count += 1
                except Exception:
                    pass
        safe_edit(bot, message.chat.id, msg.message_id, f"✅ *تم التنظيف الفوري!*\nتم حذف `{count}` ملفات مؤقتة من مساحة السيرفر.")

# ==========================================
# دوال التخطي والتحميل
# ==========================================
def bypass_1cloudfile(url):
    headers = {'User-Agent': COMMON_USER_AGENT}
    r = requests.get(url, headers=headers, timeout=20)
    match = re.search(r'l\(\s*["\']([a-fA-F0-9]{40,})["\']\s*,', r.text)
    if match:
        hex_str = match.group(1)
        direct_link = "".join(chr(int(hex_str[i:i+2], 16) ^ 0x7A) for i in range(0, len(hex_str), 2))
        if direct_link.startswith("http"):
            return direct_link
    raise Exception("❌ فشل سحب الرابط المباشر من 1cloudfile.")

def bypass_uqload(url, bot_instance, chat_id, message_id, task_id):
    try:
        if task_id and message_id:
            safe_edit(bot_instance, chat_id, message_id, "🔍 *جاري فك حماية Uqload...*", reply_markup=get_cancel_keyboard(task_id))
        headers = {'User-Agent': COMMON_USER_AGENT, 'Referer': 'https://uqload.is/'}
        r = requests.get(url, headers=headers, timeout=20, verify=False)
        packed = re.search(r"eval\(function\(p,a,c,k,e,d\)\{.*?\}\('(.*?)',(\d+),(\d+),'(.*?)'\.split\('\|'\)\)\)", r.text, re.DOTALL)
        if not packed:
            raise Exception("لم يتم العثور على مشغل الفيديو.")
        p, a, c, k = packed.group(1), int(packed.group(2)), int(packed.group(3)), packed.group(4).split('|')
        def replace(m):
            word = m.group(0)
            try:
                n = int(word, a)
                return k[n] if n < len(k) and k[n] else word
            except Exception:
                return word
        decoded = re.sub(r'\b\w+\b', replace, p)
        urls = re.findall(r'https?://[^\\"\' ]+\.m3u8[^\\"\' ]*', decoded)
        if urls:
            return urls[0], 'https://uqload.is/'
        raise Exception("لم يتم العثور على رابط الفيديو.")
    except Exception as e:
        raise Exception(f"❌ Uqload: {safe_error_text(e)}")

def bypass_vidoba(url, bot_instance, chat_id, message_id, task_id):
    session = requests.Session()
    session.headers.update({'User-Agent': COMMON_USER_AGENT, 'Accept': 'text/html,*/*;q=0.8', 'Referer': 'https://vidoba.org/'})
    try:
        if task_id and message_id:
            safe_edit(bot_instance, chat_id, message_id, "🔍 *جاري فك حماية Vidoba...*", reply_markup=get_cancel_keyboard(task_id))
        r1 = session.get(url, timeout=15, verify=False)
        data1 = {}
        for name in ['op', 'id', 'mode', 'hash']:
            match = re.search(fr'name=["\']{name}["\']\s+value=["\']([^"\']*)["\']', r1.text)
            if match:
                data1[name] = match.group(1)
        if 'hash' not in data1:
            match_code = re.search(r'vidoba\.[a-z]+/(?:d/)?([a-zA-Z0-9_]+)', url)
            if match_code:
                code = match_code.group(1) + ('_n' if not match_code.group(1).endswith(('_n', '_l', '_h')) else '')
                r1 = session.get(f"https://vidoba.org/d/{code}", timeout=15, verify=False)
                for name in ['op', 'id', 'mode', 'hash']:
                    match = re.search(fr'name=["\']{name}["\']\s+value=["\']([^"\']*)["\']', r1.text)
                    if match:
                        data1[name] = match.group(1)
            if 'hash' not in data1:
                raise Exception("لم يتم العثور على حقل الـ hash.")
        time.sleep(1)
        r2 = session.post(r1.url, data=data1, timeout=20, verify=False)
        match_link = re.search(r'href=["\'](https?://[^"\']+cdnz[^"\']+)["\']', r2.text, re.IGNORECASE) or re.search(r'href=["\'](https?://[^"\']+\.(?:mp4|mkv)[^"\']*)["\'][^>]*download-btn', r2.text, re.IGNORECASE)
        if match_link:
            return match_link.group(1).replace('&amp;', '&')
        raise Exception("فشلت كل محاولات استخراج الرابط من السيرفر.")
    except Exception as e:
        raise Exception(f"❌ Vidoba: {safe_error_text(e)}")

def bypass_player4me(url):
    try:
        session = requests.Session()
        base_url = url.split('#')[0].rstrip('/')
        session.headers.update({
            'User-Agent': COMMON_USER_AGENT,
            'Accept': 'application/json, text/plain, */*',
            'Origin': 'https://arabfleex.4meplayer.com',
            'Referer': url
        })
        match_hash = re.search(r'#([a-zA-Z0-9]+)', url)
        if not match_hash:
            raise Exception("لم يتم العثور على ID الفيديو في الرابط.")
        vid_id = match_hash.group(1).split('&')[0]

        try:
            session.get(url, timeout=10)
        except Exception:
            pass

        try:
            r_info = session.get(f"{base_url}/info?id={vid_id}", timeout=15)
            match_mp4 = re.search(r'(https?://[^\'"]+\.mp4[^\'"]*)', r_info.text.replace('\\/', '/'), re.IGNORECASE)
            if match_mp4:
                return match_mp4.group(1).replace('&amp;', '&')
        except Exception:
            pass

        api_url = f"{base_url}/api/v1/download?id={vid_id}&w=1920&h=1080&r="
        r_api = session.get(api_url, timeout=15)
        clean_text = r_api.text.replace('\\/', '/')

        match_mp4 = re.search(r'(https?://[^\'"]+\.mp4[^\'"]*)', clean_text, re.IGNORECASE)
        if match_mp4:
            return match_mp4.group(1).replace('&amp;', '&')
        raise Exception(f"لم يتم العثور على الرابط المباشر.")
    except Exception as e:
        raise Exception(f"❌ Player4Me: {safe_error_text(e)}")

def download_manager(url, filename, bot_instance, chat_id, message_id, task_id, referer=None, origin=None, custom_msg="📥 *المرحلة 1: جاري تهيئة التحميل بأفضل جودة...*"):
    if task_id and message_id:
        safe_edit(bot_instance, chat_id, message_id, custom_msg, reply_markup=get_cancel_keyboard(task_id))
    extra_headers = []
    if referer:
        extra_headers += ["--add-header", f"Referer:{referer}"]
    if origin:
        extra_headers += ["--add-header", f"Origin:{origin}"]
    yt_dlp_format = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"

    try:  # 1. yt-dlp
        cmd = ["python", "-m", "yt_dlp", "-N", "8", "--newline", "--no-warnings", "--no-check-certificate", "-f", yt_dlp_format, "--merge-output-format", "mp4", "-o", filename, "--user-agent", COMMON_USER_AGENT]
        cmd.extend(extra_headers)
        cmd.append(url)

        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        if task_id in active_tasks:
            active_tasks[task_id]['process'] = process
        last_update = time.time()
        for line in iter(process.stdout.readline, ''):
            if task_id in active_tasks and active_tasks.get(task_id, {}).get("cancel"):
                process.terminate()
                raise Exception("🛑 تم إلغاء العملية.")
            if task_id and message_id and time.time() - last_update > 3 and "[download]" in line and "%" in line:
                perc_m = re.search(r'([\d\.]+)\%', line)
                speed_m = re.search(r'at\s+([\d\.\w]+)', line)
                eta_m = re.search(r'ETA\s+([\d:]+)', line)
                if perc_m:
                    txt = f"{custom_msg.split('*')[1]}\n\n📊 التقدم: `[{make_bar(float(perc_m.group(1)))}]` *{float(perc_m.group(1))}%*\n🚀 السرعة: `{speed_m.group(1) if speed_m else '؟'}`\n⏳ الوقت: `{eta_m.group(1) if eta_m else '--:--'}`"
                    safe_edit(bot_instance, chat_id, message_id, txt, reply_markup=get_cancel_keyboard(task_id))
                    last_update = time.time()
        process.wait()
        if process.returncode == 0:
            return
    except Exception as e:
        if "تم إلغاء العملية" in str(e):
            raise e

    try:  # 2. aria2c
        cmd = ["aria2c", "-x", "8", "-s", "8", "-k", "1M", "--summary-interval=3", "--allow-overwrite=true", "--auto-file-renaming=false", "--check-certificate=false", "-U", COMMON_USER_AGENT, "-o", filename]
        if referer:
            cmd.extend(["--header", f"Referer: {referer}"])
        if origin:
            cmd.extend(["--header", f"Origin: {origin}"])
        cmd.append(url)

        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        if task_id in active_tasks:
            active_tasks[task_id]['process'] = process
        last_update = time.time()
        for line in iter(process.stdout.readline, ''):
            if task_id in active_tasks and active_tasks.get(task_id, {}).get("cancel"):
                process.terminate()
                raise Exception("🛑 تم إلغاء العملية.")
            if task_id and message_id and time.time() - last_update > 3 and "%" in line and "DL:" in line:
                perc_m = re.search(r'\((\d+)%\)', line)
                speed_m = re.search(r'DL:([^\s]+)', line)
                eta_m = re.search(r'ETA:([^\s]+)', line)
                if perc_m:
                    txt = f"{custom_msg.split('*')[1]}\n\n📊 التقدم: `[{make_bar(int(perc_m.group(1)))}]` *{int(perc_m.group(1))}%*\n🚀 السرعة: `{speed_m.group(1) if speed_m else '؟'}`\n⏳ الوقت: `{eta_m.group(1) if eta_m else '--:--'}`"
                    safe_edit(bot_instance, chat_id, message_id, txt, reply_markup=get_cancel_keyboard(task_id))
                    last_update = time.time()
        process.wait()
        if process.returncode == 0:
            return
    except Exception as e:
        if "تم إلغاء العملية" in str(e):
            raise e

    try:  # 3. requests
        headers = {'User-Agent': COMMON_USER_AGENT}
        if referer:
            headers['Referer'] = referer
        if origin:
            headers['Origin'] = origin
        with requests.get(url, stream=True, headers=headers, timeout=30, verify=False) as r:
            if r.status_code == 403:
                raise Exception("الرابط محمي (403).")
            r.raise_for_status()
            if 'text/html' in r.headers.get('Content-Type', '').lower():
                raise Exception("الرابط غير مباشر.")
            total_size = int(r.headers.get('content-length', 0))
            downloaded = 0
            start_dl_time = time.time()
            last_update = time.time()
            with open(filename, 'wb') as f:
                for chunk in r.iter_content(2 * 1024 * 1024):
                    if task_id in active_tasks and active_tasks.get(task_id, {}).get("cancel"):
                        raise Exception("🛑 تم إلغاء العملية.")
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        now = time.time()
                        if task_id and message_id and now - last_update > 3:
                            perc = (downloaded / total_size) * 100 if total_size else 0
                            speed = downloaded / (now - start_dl_time) if (now - start_dl_time) > 0 else 0
                            rem_time = (total_size - downloaded) / speed if speed > 0 and total_size else 0
                            txt = f"{custom_msg.split('*')[1]}\n\n📊 التقدم: `[{make_bar(perc)}]` *{int(perc)}%*\n🚀 السرعة: `{format_size(speed)}/s`\n⏳ الوقت: `{format_time(rem_time)}`"
                            safe_edit(bot_instance, chat_id, message_id, txt, reply_markup=get_cancel_keyboard(task_id))
                            last_update = now
            return
    except Exception as e:
        raise Exception(f"فشل التحميل. السبب: {safe_error_text(e)}")

# ==========================================
# دالة الرفع لسيرفر VK باستخدام الـ Config
# ==========================================
def upload_to_vk(file_path, safe_filename, custom_name, task_id, progress_dict, result_dict):
    site_name = "VK"
    try:
        if active_tasks.get(task_id, {}).get("cancel"):
            raise Exception("🛑 تم إلغاء العملية.")
        progress_dict[site_name] = "🔍 جلب السيرفر..."

        api_url = "https://api.vk.com/method/video.save"
        params = {
            "access_token": bot_config["VK_ACCESS_TOKEN"],
            "v": "5.199",
            "name": custom_name or safe_filename,
            "wallpost": 0
        }
        res = requests.post(api_url, data=params, timeout=15).json()

        if "error" in res:
            raise Exception(f"خطأ في API: {res['error'].get('error_msg')}")

        upload_url = res["response"]["upload_url"]
        video_id = res["response"]["video_id"]
        owner_id = res["response"]["owner_id"]
        access_key = res["response"].get("access_key", "")

        progress_dict[site_name] = "📤 جاري الرفع..."
        with open(file_path, 'rb') as fh:
            fields = {'video_file': (safe_filename, fh, 'video/mp4')}
            encoder = MultipartEncoder(fields=fields)

            def _cb(monitor):
                if active_tasks.get(task_id, {}).get("cancel"):
                    raise Exception("🛑 تم إلغاء العملية.")
                if monitor.len > 0:
                    progress_dict[site_name] = (monitor.bytes_read / monitor.len) * 100

            monitor = MultipartEncoderMonitor(encoder, _cb)
            headers = {'Content-Type': monitor.content_type}
            up_res = requests.post(upload_url, data=monitor, headers=headers, timeout=1800).json()

        if "video_hash" in up_res or "size" in up_res:
            if access_key:
                final_url = f"https://vk.com/video_ext.php?oid={owner_id}&id={video_id}&hash={access_key}"
            else:
                final_url = f"https://vk.com/video{owner_id}_{video_id}"
            result_dict[site_name] = final_url
            progress_dict[site_name] = "✅ مكتمل"
        elif "error" in up_res:
            raise Exception(f"خطأ أثناء الرفع: {up_res.get('error')}")
        else:
            raise Exception(f"استجابة غير معروفة")

    except Exception as e:
        progress_dict[site_name] = "❌ فشل"
        result_dict[site_name] = f"ERROR:{safe_error_text(e)}"

# ==========================================
# دالة الرفع الشاملة (للتعامل مع جميع السيرفرات XFS)
# ==========================================
def upload_to_xfs(domain, api_key, file_path, safe_filename, site_name, task_id, progress_dict, result_dict):
    try:
        if active_tasks.get(task_id, {}).get("cancel"):
            raise Exception("🛑 تم إلغاء العملية.")

        if site_name == "Vidara":
            progress_dict[site_name] = "🔍 جلب السيرفر..."
            headers = {'User-Agent': COMMON_USER_AGENT, 'Accept': 'application/json'}
            srv_req = requests.get(f"https://{VIDARA_API_DOMAIN}/v1/upload/server?api_key={api_key}", headers=headers, timeout=20, verify=False)
            upload_url = srv_req.json().get('result', {}).get('upload_server')

            if not upload_url:
                raise Exception("فشل في جلب سيرفر الرفع")

            with open(file_path, 'rb') as file_handle:
                fields = {'key': api_key, 'api_key': api_key, 'file': (safe_filename, file_handle, 'video/mp4')}
                encoder = MultipartEncoder(fields=fields)
                def upload_callback(monitor):
                    if active_tasks.get(task_id, {}).get("cancel"):
                        raise Exception("🛑 تم إلغاء العملية.")
                    if monitor.len > 0:
                        progress_dict[site_name] = (monitor.bytes_read / monitor.len) * 100
                monitor = MultipartEncoderMonitor(encoder, upload_callback)
                up_req = requests.post(upload_url, data=monitor, headers={'Content-Type': monitor.content_type}, timeout=1800, verify=False)
            try:
                code = up_req.json().get('filecode')
                if code:
                    result_dict[site_name] = code
                else:
                    result_dict[site_name] = f"ERROR:لم يتم العثور على الكود"
            except Exception:
                result_dict[site_name] = f"ERROR:خطأ في الاستجابة"

        else:
            progress_dict[site_name] = "🔍 جلب السيرفر..."
            headers = {'User-Agent': COMMON_USER_AGENT, 'Accept': 'application/json'}

            upload_url = None
            srv_data = {}
            for attempt in range(4):
                srv_req = requests.get(f"https://{domain}/api/upload/server?key={api_key}", headers=headers, timeout=20, verify=False)
                try:
                    srv_data = srv_req.json()
                except ValueError:
                    if attempt < 3:
                        time.sleep(5)
                        continue
                    else:
                        raise Exception(f"السيرفر معطل أو محمي")

                res_data = srv_data.get('result')
                if isinstance(res_data, str) and res_data.startswith('http'):
                    upload_url = res_data
                elif isinstance(res_data, dict):
                    upload_url = res_data.get('url') or res_data.get('upload_server')
                if not upload_url:
                    upload_url = srv_data.get('url') or srv_data.get('server') or srv_data.get('upload_url')
                if upload_url:
                    break

                msg_lower = str(srv_data.get('msg', '')).lower()
                if 'no servers' in msg_lower and attempt < 3:
                    progress_dict[site_name] = f"⏳ انتظار سيرفر... ({attempt+1}/3)"
                    time.sleep(8)
                else:
                    break

            if not upload_url:
                raise Exception(f"فشل جلب السيرفر")

            if upload_url.startswith('//'):
                upload_url = 'https:' + upload_url
            elif not upload_url.startswith('http'):
                upload_url = 'https://' + upload_url

            if site_name == "Larhu":
                from urllib.parse import urlparse as _up
                parsed = _up(upload_url)
                import socket as _sock
                try:
                    _sock.getaddrinfo(parsed.hostname, 443)
                except OSError:
                    upload_url = upload_url.replace(parsed.hostname, domain)
                    progress_dict[site_name] = "🔁 fallback للدومين الأساسي..."

            if '?' in upload_url:
                upload_url += f'&json=1&api_key={api_key}'
            else:
                upload_url += f'?json=1&api_key={api_key}'

            with open(file_path, 'rb') as file_handle:
                fields = {
                    'key': api_key,
                    'api_key': api_key,
                    'sess_id': api_key,
                    'upload_type': 'file',
                    'file': (safe_filename, file_handle, 'video/mp4')
                }
                encoder = MultipartEncoder(fields=fields)
                def upload_callback(monitor):
                    if active_tasks.get(task_id, {}).get("cancel"):
                        raise Exception("🛑 تم إلغاء العملية.")
                    if monitor.len > 0:
                        progress_dict[site_name] = (monitor.bytes_read / monitor.len) * 100
                monitor = MultipartEncoderMonitor(encoder, upload_callback)
                up_req = requests.post(upload_url, data=monitor, headers={'Content-Type': monitor.content_type}, timeout=1800, verify=False)

            try:
                data = up_req.json()
                video_code = None

                if 'files' in data and isinstance(data['files'], list) and len(data['files']) > 0:
                    video_code = data['files'][0].get('filecode') or data['files'][0].get('file_code')
                if not video_code:
                    if isinstance(data, list) and len(data) > 0:
                        video_code = data[0].get('file_code') or data[0].get('filecode')
                    elif isinstance(data, dict):
                        video_code = data.get('filecode') or data.get('file_code')
                        if not video_code and 'result' in data:
                            res_val = data['result']
                            if isinstance(res_val, str) and len(res_val) > 0 and len(res_val) < 25:
                                video_code = res_val
                            elif isinstance(res_val, dict):
                                video_code = res_val.get('filecode') or res_val.get('file_code')
                            elif isinstance(res_val, list) and len(res_val) > 0:
                                video_code = res_val[0].get('file_code') or res_val[0].get('filecode')

                if not video_code:
                    str_data = json.dumps(data)
                    match = re.search(r'"(?:file_code|filecode|code|id|fn)"\s*:\s*"([a-zA-Z0-9]+)"', str_data, re.IGNORECASE)
                    if match:
                        video_code = match.group(1)

                if video_code:
                    result_dict[site_name] = video_code
                else:
                    result_dict[site_name] = f"ERROR:الكود مفقود"
            except ValueError:
                html_text = up_req.text
                match_textarea = re.search(r"name=['\"]fn['\"][^>]*>([a-zA-Z0-9]+)<", html_text, re.IGNORECASE)
                match_input = re.search(r"name=['\"]fn['\"]\s+value=['\"]([a-zA-Z0-9]+)['\"]", html_text, re.IGNORECASE)
                if match_textarea:
                    result_dict[site_name] = match_textarea.group(1).strip()
                elif match_input:
                    result_dict[site_name] = match_input.group(1).strip()
                else:
                    result_dict[site_name] = f"ERROR:رد غير متوقع"
            except Exception as e:
                result_dict[site_name] = f"ERROR:خطأ قراءة"

        if result_dict.get(site_name) and not str(result_dict.get(site_name)).startswith("ERROR:"):
            progress_dict[site_name] = "✅ مكتمل"
        else:
            progress_dict[site_name] = "❌ فشل"

    except Exception as e:
        progress_dict[site_name] = f"❌ فشل"
        result_dict[site_name] = f"ERROR:{safe_error_text(e)}"

def upload_to_gofile(file_path, safe_filename, task_id, progress_dict, result_dict):
    site_name = "GoFile"
    try:
        if active_tasks.get(task_id, {}).get("cancel"):
            raise Exception("🛑 تم إلغاء العملية.")

        progress_dict[site_name] = "🔍 جلب السيرفر..."
        r = requests.get('https://api.gofile.io/servers', timeout=15)
        servers = r.json()['data']['servers']
        eu_servers = [s for s in servers if s.get('zone') == 'eu']
        server = (eu_servers or servers)[0]['name']

        progress_dict[site_name] = "📤 جاري الرفع..."
        with open(file_path, 'rb') as fh:
            fields = {'file': (safe_filename, fh, 'video/mp4')}
            encoder = MultipartEncoder(fields=fields)
            def _cb(monitor):
                if active_tasks.get(task_id, {}).get("cancel"):
                    raise Exception("🛑 تم إلغاء العملية.")
                if monitor.len > 0:
                    progress_dict[site_name] = (monitor.bytes_read / monitor.len) * 100
            monitor = MultipartEncoderMonitor(encoder, _cb)
            headers = {
                'Content-Type': monitor.content_type,
                'Authorization': f'Bearer {bot_config["GOFILE_TOKEN"]}'
            }
            up = requests.post(f'https://{server}.gofile.io/contents/uploadfile',
                               data=monitor, headers=headers, timeout=1800)

        progress_dict[site_name] = "🔎 استخراج الرابط..."
        data = up.json()
        if data.get('status') == 'ok':
            download_page = data['data']['downloadPage']
            result_dict[site_name] = download_page
            progress_dict[site_name] = "✅ مكتمل"
        else:
            result_dict[site_name] = f"ERROR:خطأ في رفع GoFile"
            progress_dict[site_name] = "❌ فشل"

    except Exception as e:
        progress_dict[site_name] = "❌ فشل"
        result_dict[site_name] = f"ERROR:{safe_error_text(e)}"

# ==========================================
# أوامر الدمج والباتش
# ==========================================
@bot.message_handler(commands=['merge'])
def start_merge_session(message):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    merge_sessions[message.chat.id] = []
    batch_sessions.pop(message.chat.id, None)
    bot.reply_to(message, "🧩 *وضع الدمج مفعل!*\n\nقم بإرسال الرابط **الأول** الآن.", parse_mode="Markdown")

@bot.message_handler(commands=['batch'])
def start_batch_session(message):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    merge_sessions.pop(message.chat.id, None)
    batch_sessions[message.chat.id] = []
    bot.reply_to(message, "📦 *وضع الباتش مفعل!*\n\nأرسل روابط الحلقات واحداً تلو الآخر.\nعند الانتهاء أرسل `/done`.", parse_mode="Markdown")

@bot.message_handler(commands=['done'])
def finish_session(message):
    if message.chat.id != ADMIN_CHAT_ID:
        return

    # --- باتش ---
    if message.chat.id in batch_sessions:
        links = batch_sessions.pop(message.chat.id)
        if not links:
            bot.reply_to(message, "⚠️ لم تُرسل أي روابط. استخدم `/batch` للبدء.", parse_mode="Markdown")
            return
        msg = bot.reply_to(message,
            f"✅ تم استلام *{len(links)}* رابط.\n\n"
            "📝 أرسل الاسم الأساسي للمسلسل/السلسلة\n"
            "_(مثال: `المداح` → سيصبح المداح 01, المداح 02 ...)_\n\n"
            "أو أرسل `/skip` لترقيم تلقائي فقط.",
            parse_mode="Markdown")
        bot.register_next_step_handler(msg, process_batch_name_step, links)
        return

    # --- دمج ---
    if message.chat.id in merge_sessions:
        links = merge_sessions.pop(message.chat.id)
        if not links:
            bot.reply_to(message, "⚠️ لا توجد روابط مضافة للدمج. استخدم `/merge` للبدء.", parse_mode="Markdown")
            return
        msg = bot.reply_to(message, f"✅ تم استلام `{len(links)}` روابط للدمج.\n\n📝 الرجاء إرسال **الاسم الشامل** للملف المدمج (أو أرسل `/skip` للافتراضي):", parse_mode="Markdown")
        bot.register_next_step_handler(msg, process_merge_name_step, links)

def process_batch_name_step(message, links):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    base_name = None
    if message.text and message.text.strip() != '/skip':
        base_name = re.sub(r'[^\w\s\u0600-\u06FF\-]', '', message.text.strip())[:40]

    default_servers = ["Abstream", "Larhu", "Uqload", "Vidmoly", "Vidara", "GoFile", "VK"]
    sent_msg = bot.send_message(message.chat.id, "⏳ جاري تجهيز القائمة...", parse_mode="Markdown")
    msg_id = sent_msg.message_id

    upload_selections[msg_id] = {'type': 'batch', 'links': links, 'name': base_name, 'servers': default_servers}

    preview = f"`{base_name} 01`, `{base_name} 02`, ..." if base_name else "ترقيم تلقائي"
    bot.edit_message_text(
        f"📦 *باتش ({len(links)} حلقة)*\n"
        f"✅ الاسم: {preview}\n\n"
        "🎯 اختر السيرفرات للرفع:",
        chat_id=message.chat.id, message_id=msg_id,
        reply_markup=get_selection_keyboard(msg_id), parse_mode="Markdown"
    )

def process_merge_name_step(message, links):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    custom_name = message.text.strip() if message.text and message.text.strip() != '/skip' else None

    default_servers = ["Abstream", "Larhu", "Uqload", "Vidmoly", "Vidara", "GoFile", "VK"]
    sent_msg = bot.send_message(message.chat.id, "⏳ جاري تجهيز القائمة للدمج...", parse_mode="Markdown")
    msg_id = sent_msg.message_id

    upload_selections[msg_id] = {'type': 'merge', 'links': links, 'name': custom_name, 'servers': default_servers}

    bot.edit_message_text(f"🧩 **عملية دمج ({len(links)} مقاطع)**\n✅ الاسم: `{custom_name or 'الاسم الافتراضي'}`\n\n🎯 اختر السيرفرات للرفع النهائي:",
                          chat_id=message.chat.id, message_id=msg_id,
                          reply_markup=get_selection_keyboard(msg_id), parse_mode="Markdown")

# ==========================================
# استلام الرابط وطلب الاسم
# ==========================================
@bot.message_handler(func=lambda message: message.text and message.text.startswith('http'))
def receive_url(message):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    if message.message_id in processed_messages:
        return
    processed_messages.add(message.message_id)

    if message.chat.id in batch_sessions:
        new_links = [l.strip() for l in message.text.strip().splitlines() if l.strip().startswith('http')]
        batch_sessions[message.chat.id].extend(new_links)
        count = len(batch_sessions[message.chat.id])
        bot.reply_to(message, f"✅ تم استلام *{len(new_links)}* رابط — الإجمالي: *{count}*\nأرسل المزيد أو `/done` للانتهاء.", parse_mode="Markdown")
        return

    if message.chat.id in merge_sessions:
        merge_sessions[message.chat.id].append(message.text.strip())
        count = len(merge_sessions[message.chat.id])
        bot.reply_to(message, f"✅ تم استلام الرابط رقم `{count}`.\n\nأرسل الرابط التالي، أو أرسل `/done` إذا انتهيت من كل الأجزاء.", parse_mode="Markdown")
        return

    msg = bot.reply_to(message, "⚙️ *تم التقاط الرابط!*\n\n📝 الرجاء إرسال **اسم الملف** الآن (أو أرسل `/skip` لتخطي التسمية وترك الاسم الافتراضي):", parse_mode="Markdown")
    bot.register_next_step_handler(msg, process_name_step, message.text.strip())

def process_name_step(message, url):
    if message.chat.id != ADMIN_CHAT_ID:
        return
    custom_name = message.text.strip() if message.text and message.text.strip() != '/skip' else None

    default_servers = ["Abstream", "Larhu", "Uqload", "Vidmoly", "Vidara", "GoFile", "VK"]
    sent_msg = bot.send_message(message.chat.id, "⏳ جاري تجهيز القائمة...", parse_mode="Markdown")
    msg_id = sent_msg.message_id

    upload_selections[msg_id] = {'type': 'single', 'url': url, 'name': custom_name, 'servers': default_servers}

    bot.edit_message_text(f"✅ الاسم: `{custom_name or 'الاسم الافتراضي'}`\n\n🎯 اختر السيرفرات التي تريد الرفع عليها:",
                          chat_id=message.chat.id, message_id=msg_id,
                          reply_markup=get_selection_keyboard(msg_id), parse_mode="Markdown")

def get_selection_keyboard(msg_id):
    markup = InlineKeyboardMarkup(row_width=2)
    if msg_id not in upload_selections:
        return markup

    selected = upload_selections[msg_id]['servers']
    servers_list = [("🟢 ABStream", "Abstream"), ("🟠 Larhu", "Larhu"),
                    ("🔵 Uqload", "Uqload"), ("🟣 Vidmoly", "Vidmoly"),
                    ("🟡 Vidara", "Vidara"), ("🌐 GoFile", "GoFile"), ("📘 VK", "VK")]

    buttons = []
    for label, srv in servers_list:
        text = f"✅ {label}" if srv in selected else f"⬜ {label}"
        buttons.append(InlineKeyboardButton(text, callback_data=f"sel_toggle_{srv}_{msg_id}"))

    for i in range(0, len(buttons), 2):
        if i + 1 < len(buttons):
            markup.add(buttons[i], buttons[i + 1])
        else:
            markup.add(buttons[i])

    markup.add(InlineKeyboardButton("✅ تحديد الكل", callback_data=f"sel_all_{msg_id}"),
               InlineKeyboardButton("❌ مسح التحديد", callback_data=f"sel_none_{msg_id}"))
    markup.add(InlineKeyboardButton("🚀 بـدء الـرفـع الآن", callback_data=f"sel_start_{msg_id}"))
    markup.add(InlineKeyboardButton("🛑 إلغاء العملية", callback_data=f"sel_cancel_{msg_id}"))
    return markup

@bot.callback_query_handler(func=lambda call: call.data.startswith('sel_'))
def handle_custom_selection(call):
    parts = call.data.split('_')
    action = parts[1]

    if action == "cancel":
        msg_id = int(parts[2])
        upload_selections.pop(msg_id, None)
        safe_edit(bot, call.message.chat.id, msg_id, "🛑 *تم الإلغاء.*")
        return

    if action in ["toggle", "all", "none", "start"]:
        msg_id = int(parts[-1])

        if msg_id not in upload_selections:
            bot.answer_callback_query(call.id, "⚠️ الجلسة انتهت، يرجى إعادة المحاولة.")
            return

        if action == "toggle":
            srv = parts[2]
            if srv in upload_selections[msg_id]['servers']:
                upload_selections[msg_id]['servers'].remove(srv)
            else:
                upload_selections[msg_id]['servers'].append(srv)
            bot.edit_message_reply_markup(call.message.chat.id, msg_id, reply_markup=get_selection_keyboard(msg_id))

        elif action == "all":
            upload_selections[msg_id]['servers'] = ["Abstream", "Larhu", "Uqload", "Vidmoly", "Vidara", "GoFile", "VK"]
            bot.edit_message_reply_markup(call.message.chat.id, msg_id, reply_markup=get_selection_keyboard(msg_id))

        elif action == "none":
            upload_selections[msg_id]['servers'] = []
            bot.edit_message_reply_markup(call.message.chat.id, msg_id, reply_markup=get_selection_keyboard(msg_id))

        elif action == "start":
            selected = upload_selections[msg_id]['servers']
            if not selected:
                bot.answer_callback_query(call.id, "⚠️ يجب اختيار سيرفر واحد على الأقل!", show_alert=True)
                return

            data = upload_selections.pop(msg_id)

            if data.get('type') == 'merge':
                task_info = {'type': 'merge', 'links': data['links'], 'chat_id': call.message.chat.id, 'msg_id': msg_id, 'servers': data['servers'], 'custom_name': data['name']}
                task_queue.put(task_info)
                queue_pos = task_queue.qsize()
                bot.answer_callback_query(call.id, f"✅ تمت الإضافة للطابور (ترتيبك: {queue_pos})")
                if queue_pos == 1:
                    safe_edit(bot, call.message.chat.id, msg_id, "⏳ *جاري بدء المهمة الآن...*")
                else:
                    safe_edit(bot, call.message.chat.id, msg_id, f"📝 *تمت الإضافة للطابور.*\nترتيب المهمة حالياً: `{queue_pos}`\nالرجاء الانتظار.")

            elif data.get('type') == 'batch':
                links = data['links']
                base_name = data['name']
                servers = data['servers']
                pad = len(str(len(links)))
                
                confirm_msg = bot.send_message(call.message.chat.id,
                    f"📦 *جاري إضافة {len(links)} حلقة للطابور...*", parse_mode="Markdown")

                for i, url in enumerate(links, 1):
                    ep_num = str(i).zfill(pad)
                    ep_name = f"{base_name} {ep_num}" if base_name else f"EP{ep_num}"
                    ep_task = {
                        'type': 'full',
                        'url': url,
                        'chat_id': call.message.chat.id,
                        'msg_id': None,
                        'servers': servers,
                        'custom_name': ep_name
                    }
                    task_queue.put(ep_task)

                queue_pos = task_queue.qsize()
                bot.answer_callback_query(call.id, f"✅ تمت إضافة {len(links)} حلقة للطابور!")
                bot.edit_message_text(
                    f"✅ *تمت إضافة {len(links)} حلقة للطابور بنجاح!*\n"
                    f"🔢 المهام في الطابور الآن: `{queue_pos}`\n"
                    f"⏳ البوت سيعالجهم واحدة تلو الأخرى وسيخبرك عند انتهاء كل حلقة.",
                    chat_id=call.message.chat.id, message_id=confirm_msg.message_id, parse_mode="Markdown")

            else:
                task_info = {'type': 'full', 'url': data['url'], 'chat_id': call.message.chat.id, 'msg_id': msg_id, 'servers': data['servers'], 'custom_name': data['name']}
                task_queue.put(task_info)
                queue_pos = task_queue.qsize()
                bot.answer_callback_query(call.id, f"✅ تمت الإضافة للطابور (ترتيبك: {queue_pos})")
                if queue_pos == 1:
                    safe_edit(bot, call.message.chat.id, msg_id, "⏳ *جاري بدء المهمة الآن...*")
                else:
                    safe_edit(bot, call.message.chat.id, msg_id, f"📝 *تمت الإضافة للطابور.*\nترتيب المهمة حالياً: `{queue_pos}`\nالرجاء الانتظار.")

# ==========================================
# دالة إعادة الرفع الذكية
# ==========================================
@bot.callback_query_handler(func=lambda call: call.data.startswith('retryup_'))
def handle_retry_upload(call):
    task_id = call.data.replace('retryup_', '')

    if task_id not in failed_uploads or not os.path.exists(failed_uploads[task_id]['file']):
        bot.answer_callback_query(call.id, "⚠️ الملف غير موجود. يبدو أنه تم مسحه تلقائياً.", show_alert=True)
        return

    chat_id = call.message.chat.id
    msg_id = call.message.message_id

    task_info = {'type': 'upload_only', 'chat_id': chat_id, 'msg_id': msg_id, 'task_id': task_id}
    task_queue.put(task_info)
    queue_pos = task_queue.qsize()

    bot.answer_callback_query(call.id, f"✅ تمت الإضافة لطابور الرفع (ترتيبك: {queue_pos})")
    safe_edit(bot, chat_id, msg_id, f"⏳ *تمت إضافة إعادة الرفع للطابور (ترتيبك: {queue_pos})...*")

def upload_only_logic(chat_id, message_id, task_id):
    if task_id not in failed_uploads:
        return
    data = failed_uploads[task_id]
    out_file = data['file']
    target_servers = data['servers']
    custom_name = data['name']

    active_tasks[task_id] = {"cancel": False, "process": None}

    if custom_name:
        safe_name_base = re.sub(r'[^\w\s\u0600-\u06FF-]', '', custom_name).strip()[:40] or "ArabFleex_Video"
        safe_name = f"{safe_name_base}.mp4"
    else:
        safe_name = f"Vid_{random.randint(10000, 99999)}.mp4"

    try:
        prog_dict = {s: "⏳ في الانتظار..." for s in target_servers}
        res_dict = {s: None for s in target_servers}
        threads = []

        # قراءة المفاتيح الديناميكية
        args_map = {
            "Abstream": (ABSTREAM_DOMAIN, bot_config["ABSTREAM_API_KEY"]),
            "Larhu": (LARHU_DOMAIN, bot_config["LARHU_API_KEY"]),
            "Uqload": (UQLOAD_DOMAIN, bot_config["UQLOAD_API_KEY"]),
            "Vidmoly": (VIDMOLY_DOMAIN, bot_config["VIDMOLY_API_KEY"]),
            "Vidara": (VIDARA_API_DOMAIN, bot_config["VIDARA_API_KEY"]),
        }

        for site in target_servers:
            if site == "GoFile":
                t = threading.Thread(target=upload_to_gofile, args=(out_file, safe_name, task_id, prog_dict, res_dict))
            elif site == "VK":
                t = threading.Thread(target=upload_to_vk, args=(out_file, safe_name, custom_name, task_id, prog_dict, res_dict))
            else:
                t = threading.Thread(target=upload_to_xfs, args=(args_map[site][0], args_map[site][1], out_file, safe_name, site, task_id, prog_dict, res_dict))
            threads.append(t)
            t.start()
            time.sleep(3)

        last_upd = time.time()
        while any(t.is_alive() for t in threads):
            if active_tasks[task_id].get("cancel"):
                break
            if time.time() - last_upd > 3:
                txt = "🚀 *المرحلة 2: جاري إعادة الرفع للسيرفرات...*\n\n"
                for site in target_servers:
                    st = prog_dict[site]
                    emj = '🟢' if site == 'Abstream' else '🟠' if site == 'Larhu' else '🔵' if site == 'Uqload' else '🟣' if site == 'Vidmoly' else '🟡' if site == 'Vidara' else '📘' if site == 'VK' else '🌐'
                    if isinstance(st, float):
                        txt += f"{emj} *{site}:* `[{make_bar(st)}]` *{int(st)}%*\n"
                    else:
                        txt += f"{emj} *{site}:* `{st}`\n"
                safe_edit(bot, chat_id, message_id, txt.strip(), reply_markup=get_cancel_keyboard(task_id))
                last_upd = time.time()
            time.sleep(1)

        for t in threads:
            t.join()
        if active_tasks[task_id].get("cancel"):
            raise Exception("🛑 تم إلغاء العملية.")

        watch_links, download_links, failed_sites = [], [], []

        for site in target_servers:
            code = res_dict.get(site)
            if code and not str(code).startswith("ERROR:"):
                if site == 'Abstream':
                    url = f"https://abstream.to/embed-{code}.html"
                    watch_links.append(f"🟢 *ABStream:* `{url}`")
                elif site == 'Larhu':
                    url = f"https://larhu.website/embed-{code}.html"
                    watch_links.append(f"🟠 *Larhu:* `{url}`")
                elif site == 'Vidmoly':
                    url = f"https://vidmoly.biz/embed-{code}.html"
                    watch_links.append(f"🟣 *Vidmoly:* `{url}`")
                elif site == 'Uqload':
                    w_url = f"https://uqload.is/embed-{code}.html"
                    d_url = f"https://uqload.is/{code}"
                    watch_links.append(f"🔵 *Uqload:* `{w_url}`")
                    download_links.append(f"🔵 *Uqload:* `{d_url}`")
                elif site == 'Vidara':
                    if str(code).startswith('http'):
                        w_url = code
                    else:
                        w_url = f"https://vidaraa.cc/e/{code}"
                    watch_links.append(f"🟡 *Vidara:* `{w_url}`")
                elif site == 'GoFile':
                    download_links.append(f"🌐 *GoFile:* `{code}`")
                elif site == 'VK':
                    watch_links.append(f"📘 *VK:* `{code}`")
            else:
                err_text = str(code).replace("ERROR:", "") if code else "فشل غير معروف"
                failed_sites.append(f"❌ *{site}:* `{err_text}`")

        if not watch_links and not download_links:
            raise Exception("لم يتم العثور على أي روابط بعد الرفع.")

        res_txt = f"🎉 *اكتملت المهمة بنجاح!*\n🎬 `{custom_name or 'فيديو جديد'}`\n\n"
        if watch_links:
            res_txt += "📺 *روابط المشاهدة:*\n" + "\n".join(watch_links) + "\n\n"
        if download_links:
            res_txt += "📥 *روابط التحميل المباشر:*\n" + "\n".join(download_links) + "\n\n"
        if failed_sites:
            res_txt += "⚠️ *سيرفرات فشل الرفع عليها:*\n" + "\n".join(failed_sites)

        safe_edit(bot, chat_id, message_id, "✅ *تم الانتهاء من إعادة الرفع! الروابط في الأسفل 👇*")
        bot.send_message(chat_id, res_txt, parse_mode="Markdown", reply_to_message_id=message_id)

        failed_uploads.pop(task_id, None)
        if os.path.exists(out_file):
            os.remove(out_file)

    except Exception as e:
        markup = InlineKeyboardMarkup()
        markup.add(InlineKeyboardButton("♻️ إعادة رفع الفيديو", callback_data=f"retryup_{task_id}"))
        safe_edit(bot, chat_id, message_id, f"❌ *توقفت إعادة الرفع:*\n`{safe_error_text(e)}`", reply_markup=markup)
    finally:
        active_tasks.pop(task_id, None)

# ==========================================
# الدالة الرئيسية للتحميل والرفع (فيديو واحد أو ضمن باتش)
# ==========================================
def process_logic(url, chat_id, message_id, target_servers, custom_name):
    if not message_id:
        msg = bot.send_message(chat_id, f"⏳ جاري بدء مهمة: `{custom_name}`...", parse_mode="Markdown")
        message_id = msg.message_id

    task_id = f"{chat_id}_{message_id}_{int(time.time())}"
    active_tasks[task_id] = {"cancel": False, "process": None}

    out_file = f"out_{task_id}.mp4"
    success = False

    try:
        ref = None
        org = None
        if "4meplayer" in url or "player4me" in url:
            safe_edit(bot, chat_id, message_id, "🔍 *جاري التخطي: Player4Me...*", reply_markup=get_cancel_keyboard(task_id))
            url = bypass_player4me(url)
            ref = "https://arabfleex.4meplayer.com/"
        elif "vidoba" in url:
            safe_edit(bot, chat_id, message_id, "🔍 *جاري التخطي: Vidoba...*", reply_markup=get_cancel_keyboard(task_id))
            url = bypass_vidoba(url, bot, chat_id, message_id, task_id)
            ref = "https://vidoba.org/"
        elif "1cloudfile" in url:
            safe_edit(bot, chat_id, message_id, "🔍 *جاري التخطي: 1cloudfile...*", reply_markup=get_cancel_keyboard(task_id))
            url = bypass_1cloudfile(url)
        elif "up4ever" in url or "/d/" in url:
            safe_edit(bot, chat_id, message_id, "🔍 *جاري جلب الملف: Up4Ever...*", reply_markup=get_cancel_keyboard(task_id))
            ref = "https://www.up-4ever.net/"
        elif "uqload" in url and (".mp4" in url or "/v/" in url):
            ref = "https://uqload.is/"
            org = "https://uqload.is"
        elif "uqload" in url:
            safe_edit(bot, chat_id, message_id, "🔍 *جاري التخطي: Uqload...*", reply_markup=get_cancel_keyboard(task_id))
            url, ref = bypass_uqload(url, bot, chat_id, message_id, task_id)

        if custom_name:
            safe_name_base = re.sub(r'[^\w\s\u0600-\u06FF-]', '', custom_name).strip()[:40] or "ArabFleex_Video"
            safe_name = f"{safe_name_base}.mp4"
        else:
            safe_name = f"Vid_{random.randint(10000, 99999)}.mp4"

        custom_dl_msg = f"📥 *المرحلة 1: جاري تحميل [{custom_name}]...*" if custom_name else "📥 *المرحلة 1: جاري تهيئة التحميل بأفضل جودة...*"
        download_manager(url, out_file, bot, chat_id, message_id, task_id, referer=ref, origin=org, custom_msg=custom_dl_msg)
        
        if not os.path.exists(out_file) or os.path.getsize(out_file) < 500000:
            raise Exception("❌ الملف تالف أو فارغ.")

        prog_dict = {s: "⏳ في الانتظار..." for s in target_servers}
        res_dict = {s: None for s in target_servers}
        threads = []

        # قراءة المفاتيح الديناميكية
        args_map = {
            "Abstream": (ABSTREAM_DOMAIN, bot_config["ABSTREAM_API_KEY"]),
            "Larhu": (LARHU_DOMAIN, bot_config["LARHU_API_KEY"]),
            "Uqload": (UQLOAD_DOMAIN, bot_config["UQLOAD_API_KEY"]),
            "Vidmoly": (VIDMOLY_DOMAIN, bot_config["VIDMOLY_API_KEY"]),
            "Vidara": (VIDARA_API_DOMAIN, bot_config["VIDARA_API_KEY"]),
        }

        for site in target_servers:
            if site == "GoFile":
                t = threading.Thread(target=upload_to_gofile, args=(out_file, safe_name, task_id, prog_dict, res_dict))
            elif site == "VK":
                t = threading.Thread(target=upload_to_vk, args=(out_file, safe_name, custom_name, task_id, prog_dict, res_dict))
            else:
                t = threading.Thread(target=upload_to_xfs, args=(args_map[site][0], args_map[site][1], out_file, safe_name, site, task_id, prog_dict, res_dict))
            threads.append(t)
            t.start()
            time.sleep(3)

        last_upd = time.time()
        while any(t.is_alive() for t in threads):
            if active_tasks[task_id].get("cancel"):
                break
            if time.time() - last_upd > 3:
                txt = f"🚀 *المرحلة 2: جاري الرفع للسيرفرات [{custom_name or ''}]...*\n\n"
                for site in target_servers:
                    st = prog_dict[site]
                    emj = '🟢' if site == 'Abstream' else '🟠' if site == 'Larhu' else '🔵' if site == 'Uqload' else '🟣' if site == 'Vidmoly' else '🟡' if site == 'Vidara' else '📘' if site == 'VK' else '🌐'
                    if isinstance(st, float):
                        txt += f"{emj} *{site}:* `[{make_bar(st)}]` *{int(st)}%*\n"
                    else:
                        txt += f"{emj} *{site}:* `{st}`\n"
                safe_edit(bot, chat_id, message_id, txt.strip(), reply_markup=get_cancel_keyboard(task_id))
                last_upd = time.time()
            time.sleep(1)

        for t in threads:
            t.join()
        if active_tasks[task_id].get("cancel"):
            raise Exception("🛑 تم إلغاء العملية.")

        watch_links, download_links, failed_sites = [], [], []

        for site in target_servers:
            code = res_dict.get(site)
            if code and not str(code).startswith("ERROR:"):
                if site == 'Abstream':
                    url = f"https://abstream.to/embed-{code}.html"
                    watch_links.append(f"🟢 *ABStream:* `{url}`")
                elif site == 'Larhu':
                    url = f"https://larhu.website/embed-{code}.html"
                    watch_links.append(f"🟠 *Larhu:* `{url}`")
                elif site == 'Vidmoly':
                    url = f"https://vidmoly.biz/embed-{code}.html"
                    watch_links.append(f"🟣 *Vidmoly:* `{url}`")
                elif site == 'Uqload':
                    w_url = f"https://uqload.is/embed-{code}.html"
                    d_url = f"https://uqload.is/{code}"
                    watch_links.append(f"🔵 *Uqload:* `{w_url}`")
                    download_links.append(f"🔵 *Uqload:* `{d_url}`")
                elif site == 'Vidara':
                    if str(code).startswith('http'):
                        w_url = code
                    else:
                        w_url = f"https://vidaraa.cc/e/{code}"
                    watch_links.append(f"🟡 *Vidara:* `{w_url}`")
                elif site == 'GoFile':
                    download_links.append(f"🌐 *GoFile:* `{code}`")
                elif site == 'VK':
                    watch_links.append(f"📘 *VK:* `{code}`")
            else:
                err_text = str(code).replace("ERROR:", "") if code else "فشل غير معروف"
                failed_sites.append(f"❌ *{site}:* `{err_text}`")

        if not watch_links and not download_links:
            raise Exception("لم يتم العثور على أي روابط بعد الرفع.")

        success = True
        
        res_txt = f"🎉 *اكتملت المهمة بنجاح!*\n🎬 `{custom_name or 'فيديو جديد'}`\n\n"
        if watch_links:
            res_txt += "📺 *روابط المشاهدة:*\n" + "\n".join(watch_links) + "\n\n"
        if download_links:
            res_txt += "📥 *روابط التحميل المباشر:*\n" + "\n".join(download_links) + "\n\n"
        if failed_sites:
            res_txt += "⚠️ *سيرفرات فشل الرفع عليها:*\n" + "\n".join(failed_sites)

        safe_edit(bot, chat_id, message_id, "✅ *تم الانتهاء من السحب والرفع! الروابط في الأسفل 👇*")
        bot.send_message(chat_id, res_txt, parse_mode="Markdown", reply_to_message_id=message_id)

    except Exception as e:
        markup = None
        if os.path.exists(out_file):
            failed_uploads[task_id] = {'file': out_file, 'name': custom_name, 'servers': target_servers}
            markup = InlineKeyboardMarkup()
            markup.add(InlineKeyboardButton("♻️ إعادة رفع الفيديو جاهز", callback_data=f"retryup_{task_id}"))

        safe_edit(bot, chat_id, message_id, f"❌ *توقفت المهمة:*\n`{safe_error_text(e)}`", reply_markup=markup)

    finally:
        active_tasks.pop(task_id, None)
        if success and os.path.exists(out_file):
            os.remove(out_file)

# ==========================================
# الدالة الرئيسية للدمج والرفع (متعدد الفيديوهات)
# ==========================================
def merge_process_logic(links_list, chat_id, message_id, target_servers, custom_name):
    task_id = f"merge_{chat_id}_{message_id}"
    active_tasks[task_id] = {"cancel": False, "process": None}

    merged_out_file = f"out_{task_id}.mp4"
    concat_txt_file = f"concat_{task_id}.txt"
    downloaded_parts = []
    success = False

    try:
        for i, url in enumerate(links_list, 1):
            if active_tasks[task_id].get("cancel"):
                raise Exception("🛑 تم إلغاء العملية.")

            part_filename = f"part_{task_id}_{i}.mp4"
            custom_msg = f"📥 *المرحلة 1: جاري تحميل المقطع ({i}/{len(links_list)})...*"

            ref = None
            org = None
            if "4meplayer" in url or "player4me" in url:
                url = bypass_player4me(url)
                ref = "https://arabfleex.4meplayer.com/"
            elif "vidoba" in url:
                url = bypass_vidoba(url, bot, chat_id, message_id, task_id)
                ref = "https://vidoba.org/"
            elif "1cloudfile" in url:
                url = bypass_1cloudfile(url)
            elif "up4ever" in url or "/d/" in url:
                ref = "https://www.up-4ever.net/"
            elif "uqload" in url and (".mp4" in url or "/v/" in url):
                ref = "https://uqload.is/"
                org = "https://uqload.is"
            elif "uqload" in url:
                url, ref = bypass_uqload(url, bot, chat_id, message_id, task_id)
            download_manager(url, part_filename, bot, chat_id, message_id, task_id, referer=ref, origin=org, custom_msg=custom_msg)

            if not os.path.exists(part_filename) or os.path.getsize(part_filename) < 500000:
                raise Exception(f"❌ المقطع رقم {i} تالف أو فارغ.")
            downloaded_parts.append(part_filename)

        if active_tasks[task_id].get("cancel"):
            raise Exception("🛑 تم إلغاء العملية.")
        safe_edit(bot, chat_id, message_id, "🧩 *المرحلة 2: جاري دمج المقاطع بسرعة فائقة...*", reply_markup=get_cancel_keyboard(task_id))

        with open(concat_txt_file, 'w', encoding='utf-8') as f:
            for part in downloaded_parts:
                f.write(f"file '{part}'\n")

        ffmpeg_cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt_file, "-c", "copy", merged_out_file]
        process = subprocess.Popen(ffmpeg_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        active_tasks[task_id]['process'] = process
        stdout, stderr = process.communicate()

        if process.returncode != 0 or not os.path.exists(merged_out_file):
            raise Exception("❌ فشل عملية الدمج. تأكد من تثبيت FFmpeg وأن الفيديوهات بنفس الصيغة.")

        for part in downloaded_parts:
            try:
                os.remove(part)
            except Exception:
                pass
        try:
            os.remove(concat_txt_file)
        except Exception:
            pass

        if custom_name:
            safe_name_base = re.sub(r'[^\w\s\u0600-\u06FF-]', '', custom_name).strip()[:40] or "ArabFleex_Merged"
            safe_name = f"{safe_name_base}.mp4"
        else:
            safe_name = f"MergedVid_{random.randint(10000, 99999)}.mp4"

        prog_dict = {s: "⏳ في الانتظار..." for s in target_servers}
        res_dict = {s: None for s in target_servers}
        threads = []

        # قراءة المفاتيح الديناميكية
        args_map = {
            "Abstream": (ABSTREAM_DOMAIN, bot_config["ABSTREAM_API_KEY"]),
            "Larhu": (LARHU_DOMAIN, bot_config["LARHU_API_KEY"]),
            "Uqload": (UQLOAD_DOMAIN, bot_config["UQLOAD_API_KEY"]),
            "Vidmoly": (VIDMOLY_DOMAIN, bot_config["VIDMOLY_API_KEY"]),
            "Vidara": (VIDARA_API_DOMAIN, bot_config["VIDARA_API_KEY"]),
        }

        for site in target_servers:
            if site == "GoFile":
                t = threading.Thread(target=upload_to_gofile, args=(merged_out_file, safe_name, task_id, prog_dict, res_dict))
            elif site == "VK":
                t = threading.Thread(target=upload_to_vk, args=(merged_out_file, safe_name, custom_name, task_id, prog_dict, res_dict))
            else:
                t = threading.Thread(target=upload_to_xfs, args=(args_map[site][0], args_map[site][1], merged_out_file, safe_name, site, task_id, prog_dict, res_dict))
            threads.append(t)
            t.start()
            time.sleep(3)

        last_upd = time.time()
        while any(t.is_alive() for t in threads):
            if active_tasks[task_id].get("cancel"):
                break
            if time.time() - last_upd > 3:
                txt = "🚀 *المرحلة 3: جاري رفع الفيديو المدمج...*\n\n"
                for site in target_servers:
                    st = prog_dict[site]
                    emj = '🟢' if site == 'Abstream' else '🟠' if site == 'Larhu' else '🔵' if site == 'Uqload' else '🟣' if site == 'Vidmoly' else '🟡' if site == 'Vidara' else '📘' if site == 'VK' else '🌐'
                    if isinstance(st, float):
                        txt += f"{emj} *{site}:* `[{make_bar(st)}]` *{int(st)}%*\n"
                    else:
                        txt += f"{emj} *{site}:* `{st}`\n"
                safe_edit(bot, chat_id, message_id, txt.strip(), reply_markup=get_cancel_keyboard(task_id))
                last_upd = time.time()
            time.sleep(1)

        for t in threads:
            t.join()
        if active_tasks[task_id].get("cancel"):
            raise Exception("🛑 تم إلغاء العملية.")

        watch_links, download_links, failed_sites = [], [], []

        for site in target_servers:
            code = res_dict.get(site)
            if code and not str(code).startswith("ERROR:"):
                if site == 'Abstream':
                    url = f"https://abstream.to/embed-{code}.html"
                    watch_links.append(f"🟢 *ABStream:* `{url}`")
                elif site == 'Larhu':
                    url = f"https://larhu.website/embed-{code}.html"
                    watch_links.append(f"🟠 *Larhu:* `{url}`")
                elif site == 'Vidmoly':
                    url = f"https://vidmoly.biz/embed-{code}.html"
                    watch_links.append(f"🟣 *Vidmoly:* `{url}`")
                elif site == 'Uqload':
                    w_url = f"https://uqload.is/embed-{code}.html"
                    d_url = f"https://uqload.is/{code}"
                    watch_links.append(f"🔵 *Uqload:* `{w_url}`")
                    download_links.append(f"🔵 *Uqload:* `{d_url}`")
                elif site == 'Vidara':
                    if str(code).startswith('http'):
                        w_url = code
                    else:
                        w_url = f"https://vidaraa.cc/e/{code}"
                    watch_links.append(f"🟡 *Vidara:* `{w_url}`")
                elif site == 'GoFile':
                    download_links.append(f"🌐 *GoFile:* `{code}`")
                elif site == 'VK':
                    watch_links.append(f"📘 *VK:* `{code}`")
            else:
                err_text = str(code).replace("ERROR:", "") if code else "فشل غير معروف"
                failed_sites.append(f"❌ *{site}:* `{err_text}`")

        if not watch_links and not download_links:
            raise Exception("لم يتم العثور على أي روابط بعد الرفع.")

        success = True
        
        res_txt = f"🎉 *اكتملت المهمة بنجاح (مدمج)!*\n🎬 `{custom_name or 'فيديو جديد'}`\n\n"
        if watch_links:
            res_txt += "📺 *روابط المشاهدة:*\n" + "\n".join(watch_links) + "\n\n"
        if download_links:
            res_txt += "📥 *روابط التحميل المباشر:*\n" + "\n".join(download_links) + "\n\n"
        if failed_sites:
            res_txt += "⚠️ *سيرفرات فشل الرفع عليها:*\n" + "\n".join(failed_sites)

        safe_edit(bot, chat_id, message_id, "✅ *تم الانتهاء من الدمج والرفع! الروابط في الأسفل 👇*")
        bot.send_message(chat_id, res_txt, parse_mode="Markdown", reply_to_message_id=message_id)

    except Exception as e:
        markup = None
        if os.path.exists(merged_out_file):
            failed_uploads[task_id] = {'file': merged_out_file, 'name': custom_name, 'servers': target_servers}
            markup = InlineKeyboardMarkup()
            markup.add(InlineKeyboardButton("♻️ إعادة رفع الفيديو جاهز", callback_data=f"retryup_{task_id}"))

        safe_edit(bot, chat_id, message_id, f"❌ *توقفت المهمة:*\n`{safe_error_text(e)}`", reply_markup=markup)
    finally:
        active_tasks.pop(task_id, None)
        if success and os.path.exists(merged_out_file):
            os.remove(merged_out_file)
        elif not os.path.exists(merged_out_file):
            failed_uploads.pop(task_id, None)

try:
    bot.remove_webhook()
    
    # إعداد قائمة الأوامر (الثلاث شرط اللي بتظهر تحت في البوت)
    bot.set_my_commands([
        BotCommand("start", "بدء البوت وعرض القائمة"),
        BotCommand("batch", "رفع عدة حلقات دفعة واحدة (باتش)"),
        BotCommand("merge", "دمج عدة أجزاء في فيديو واحد"),
        BotCommand("keys", "تغيير وإدارة مفاتيح الـ API"),
        BotCommand("queue", "عرض قائمة الفيديوهات المنتظرة"),
        BotCommand("check", "فحص اتصال سيرفرات الرفع"),
        BotCommand("stats", "حالة استهلاك السيرفر (رام/معالج)"),
        BotCommand("clearqueue", "حذف كل المهام المنتظرة بالطابور"),
        BotCommand("clean", "تنظيف الملفات المؤقتة يدوياً")
    ])
    
    print(f"🤖 Bot Started - {VERSION}")
    bot.infinity_polling(skip_pending=True)
except Exception as e:
    print(f"❌ Error: {e}")