import ast
import datetime
import operator
import os
import re
import secrets
import string
import pyautogui
import pyperclip
import qrcode
import requests
from logger import log_command, log_error
from voice import speak

QR_DIR = os.path.join(os.getcwd(), "QRCodes")
os.makedirs(QR_DIR, exist_ok=True)


def clipboard_copy(query, speak_out=True):
    text_to_copy = query.replace("copy to clipboard", "").replace("copy clipboard", "").replace("copy", "").strip()
    if not text_to_copy:
        msg = "What text would you like me to copy to the clipboard?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    pyperclip.copy(text_to_copy)
    msg = f"Copied '{text_to_copy}' to your clipboard."
    if speak_out:
        speak("Text copied to clipboard.")
    log_command(query, msg)
    return {"success": True, "message": msg, "text": text_to_copy}


def clipboard_read(speak_out=True):
    try:
        content = pyperclip.paste()
        if content and content.strip():
            msg = f"Clipboard content: {content.strip()}"
            if speak_out:
                speak("Here is what is currently on your clipboard.")
                speak(content[:150])
            log_command("read clipboard", msg)
            return {"success": True, "message": msg, "content": content}
        else:
            msg = "Your clipboard is currently empty."
            if speak_out:
                speak(msg)
            return {"success": True, "message": msg, "content": ""}
    except Exception as e:
        log_error("Clipboard read error", e)
        msg = "Unable to read clipboard content."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def generate_qr_code(query, speak_out=True):
    data = query.replace("generate qr code for", "").replace("generate qr code", "").replace("make qr code", "").replace("qr code", "").strip()
    if not data:
        msg = "What text or URL should I generate a QR code for?"
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    try:
        qr = qrcode.QRCode(version=1, box_size=10, border=4)
        qr.add_data(data)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white")
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"qr_{timestamp}.png"
        filepath = os.path.join(QR_DIR, filename)
        img.save(filepath)

        msg = f"QR code generated for '{data}'."
        if speak_out:
            speak("QR code generated successfully.")
            try:
                os.startfile(filepath)
            except Exception:
                pass
        log_command(query, msg)
        return {
            "success": True,
            "message": msg,
            "filename": filename,
            "filepath": filepath,
            "url": f"/QRCodes/{filename}",
            "data": data
        }
    except Exception as e:
        log_error(f"QR code generation error for {data}", e)
        msg = "Failed to generate QR code."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}


def generate_password(query="", length=14, speak_out=True):
    if query:
        match = re.search(r"(\d+)", query)
        if match:
            length = max(6, min(64, int(match.group(1))))

    chars = string.ascii_letters + string.digits + "!@#$%^&*()_+-="
    password = "".join(secrets.choice(chars) for _ in range(length))

    try:
        pyperclip.copy(password)
    except Exception:
        pass

    msg = f"Generated {length}-character secure password and copied it to clipboard."
    if speak_out:
        speak(f"Generated a {length}-character secure password and copied it to your clipboard.")
    log_command(query or "generate password", f"Generated {length}-character password")
    return {"success": True, "message": msg, "password": password, "length": length}


def convert_currency(query="", amount=100, from_curr="USD", to_curr="INR", speak_out=True):
    if query:
        match = re.search(r"(\d+(?:\.\d+)?)\s*([a-zA-Z]{3})\s*(?:to|in)\s*([a-zA-Z]{3})", query)
        if match:
            amount = float(match.group(1))
            from_curr = match.group(2).upper()
            to_curr = match.group(3).upper()

    try:
        url = f"https://open.er-api.com/v6/latest/{from_curr}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            data = res.json()
            rates = data.get("rates", {})
            if to_curr in rates:
                converted = round(amount * rates[to_curr], 2)
                rate = rates[to_curr]
                msg = f"{amount} {from_curr} is equal to {converted} {to_curr}."
                if speak_out:
                    speak(msg)
                log_command(query or "currency convert", msg)
                return {
                    "success": True,
                    "message": msg,
                    "amount": amount,
                    "from_curr": from_curr,
                    "to_curr": to_curr,
                    "converted": converted,
                    "rate": rate
                }
    except Exception as e:
        log_error("Currency converter API error", e)

    msg = f"Unable to convert {from_curr} to {to_curr}."
    if speak_out:
        speak(msg)
    return {"success": False, "message": msg}


def convert_units(query, speak_out=True):
    km_to_mile = re.search(r"(\d+(?:\.\d+)?)\s*(?:km|kilometer|kilometers)\s*(?:to|in)\s*(?:mile|miles)", query)
    if km_to_mile:
        val = float(km_to_mile.group(1))
        res = round(val * 0.621371, 2)
        msg = f"{val} kilometers is equal to {res} miles."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "result": res, "unit": "miles"}

    mile_to_km = re.search(r"(\d+(?:\.\d+)?)\s*(?:mile|miles)\s*(?:to|in)\s*(?:km|kilometer|kilometers)", query)
    if mile_to_km:
        val = float(mile_to_km.group(1))
        res = round(val / 0.621371, 2)
        msg = f"{val} miles is equal to {res} kilometers."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "result": res, "unit": "km"}

    kg_to_lb = re.search(r"(\d+(?:\.\d+)?)\s*(?:kg|kilogram|kilograms)\s*(?:to|in)\s*(?:lb|lbs|pound|pounds)", query)
    if kg_to_lb:
        val = float(kg_to_lb.group(1))
        res = round(val * 2.20462, 2)
        msg = f"{val} kilograms is equal to {res} pounds."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "result": res, "unit": "lbs"}

    lb_to_kg = re.search(r"(\d+(?:\.\d+)?)\s*(?:lb|lbs|pound|pounds)\s*(?:to|in)\s*(?:kg|kilogram|kilograms)", query)
    if lb_to_kg:
        val = float(lb_to_kg.group(1))
        res = round(val / 2.20462, 2)
        msg = f"{val} pounds is equal to {res} kilograms."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "result": res, "unit": "kg"}

    c_to_f = re.search(r"(\d+(?:\.\d+)?)\s*(?:celsius|c)\s*(?:to|in)\s*(?:fahrenheit|f)", query)
    if c_to_f:
        val = float(c_to_f.group(1))
        res = round((val * 9 / 5) + 32, 2)
        msg = f"{val} degrees Celsius is equal to {res} degrees Fahrenheit."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "result": res, "unit": "°F"}

    f_to_c = re.search(r"(\d+(?:\.\d+)?)\s*(?:fahrenheit|f)\s*(?:to|in)\s*(?:celsius|c)", query)
    if f_to_c:
        val = float(f_to_c.group(1))
        res = round((val - 32) * 5 / 9, 2)
        msg = f"{val} degrees Fahrenheit is equal to {res} degrees Celsius."
        if speak_out:
            speak(msg)
        log_command(query, msg)
        return {"success": True, "message": msg, "result": res, "unit": "°C"}

    msg = "Unit conversion format: e.g. convert 10 km to miles, 50 kg to lbs, or 37 celsius to fahrenheit."
    if speak_out:
        speak(msg)
    return {"success": False, "message": msg}


_SAFE_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def safe_eval_math(expr_str: str):
    """Evaluate basic arithmetic safely using AST parsing with magnitude bounds."""
    if not expr_str or len(expr_str) > 120:
        raise ValueError("Expression empty or too long")

    normalized = expr_str.replace("^", "**").strip()
    tree = ast.parse(normalized, mode="eval")

    def _eval_node(node):
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                if abs(node.value) > 1e12:
                    raise ValueError("Numeric literal too large")
                return node.value
            raise ValueError("Unsupported constant type")
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
            return _SAFE_UNARY_OPS[type(node.op)](_eval_node(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
            left = _eval_node(node.left)
            right = _eval_node(node.right)
            if isinstance(node.op, ast.Pow):
                if abs(right) > 100 or abs(left) > 10000:
                    raise ValueError("Exponent or base exceeds safety limit")
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                raise ZeroDivisionError("Division by zero")
            val = _SAFE_BIN_OPS[type(node.op)](left, right)
            if isinstance(val, (int, float)) and abs(val) > 1e18:
                raise ValueError("Computed result exceeds safety limit")
            return val
        raise ValueError(f"Unsupported syntax node: {type(node).__name__}")

    return _eval_node(tree)


def calculate(query, speak_out=True):
    expr = query.replace("calculate", "").replace("what is", "").replace("math", "").strip()

    expr = expr.replace("plus", "+").replace("minus", "-")
    expr = expr.replace("multiplied by", "*").replace("times", "*").replace("into", "*")
    expr = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", "*", expr)
    expr = expr.replace("divided by", "/").replace("divided", "/").replace("over", "/")
    expr = expr.replace("power", "**").replace("raised to", "**")

    clean_expr = re.sub(r"[^\d\.\+\-\*\/\(\)\s\*\^%]", "", expr)

    if not clean_expr.strip():
        msg = "Could not parse mathematical expression."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg}

    try:
        result = safe_eval_math(clean_expr)
        if isinstance(result, float) and result.is_integer():
            result = int(result)
        msg = f"The result of {clean_expr} is {result}"
        if speak_out:
            speak(f"The result is {result}")
        log_command(query, msg)
        return {"success": True, "message": msg, "expression": clean_expr, "result": result}
    except Exception as e:
        log_error("Calculator evaluation error", e)
        msg = "Unable to calculate result safely."
        if speak_out:
            speak(msg)
        return {"success": False, "message": msg, "error": str(e)}
