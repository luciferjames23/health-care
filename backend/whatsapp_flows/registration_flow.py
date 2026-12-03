"""
registration_flow.py
====================
Single source for the WhatsApp Flow (native form) used for new-patient registration.

One template + one translations map produce the Flow JSON for every supported language;
generate it with `python whatsapp_flows/manage_flows.py generate`. The generated files in
whatsapp_flows/generated/ are what gets uploaded to Meta.

The form returns (Footer "complete" payload):
    full_name, date_of_birth (YYYY-MM-DD), gender (Male|Female|Other), phone, email, consent
Server-side validation of every field happens in services/registration_flow_service.py.
"""

from typing import Dict

FLOW_JSON_VERSION = "6.3"
SCREEN_ID = "REGISTRATION"
GENDER_IDS = ("Male", "Female", "Other")

# Bot language name (as stored in conversation state) -> language code used in flow names
# and env variables (WHATSAPP_FLOW_ID_REGISTRATION_<CODE>).
LANGUAGE_CODES: Dict[str, str] = {
    "ENGLISH": "EN",
    "TAMIL": "TA",
    "HINDI": "HI",
    "TELUGU": "TE",
    "MALAYALAM": "ML",
    "KANNADA": "KN",
    "URDU": "UR",
}

# Meta Flow JSON text limits (characters) for the components used here.
TEXT_LIMITS = {
    "title": 30, "intro": 80, "name_label": 20, "name_helper": 80, "dob_label": 40,
    "dob_helper": 80, "gender_label": 30, "male": 30, "female": 30, "other": 30,
    "phone_label": 20, "phone_helper": 80, "email_label": 20, "email_helper": 80,
    "consent": 120, "submit": 35,
}

# Form text per language. Non-English entries are machine-assisted translations and are
# flagged for review by a native speaker before production use.
TEXT: Dict[str, Dict[str, str]] = {
    "ENGLISH": {
        "title": "Patient Registration",
        "intro": "Please fill in your details to register.",
        "name_label": "Full name",
        "name_helper": "As on your ID card",
        "dob_label": "Date of birth",
        "dob_helper": "Select your date of birth",
        "gender_label": "Gender",
        "male": "Male", "female": "Female", "other": "Other",
        "phone_label": "Phone number",
        "phone_helper": "Mobile number with country code",
        "email_label": "Email",
        "email_helper": "Optional, for appointment updates",
        "consent": "I agree to the hospital storing my details to provide care and appointment services.",
        "submit": "Submit",
    },
    "TAMIL": {
        "title": "நோயாளி பதிவு",
        "intro": "பதிவு செய்ய உங்கள் விவரங்களை நிரப்பவும்.",
        "name_label": "முழு பெயர்",
        "name_helper": "அடையாள அட்டையில் உள்ளபடி",
        "dob_label": "பிறந்த தேதி",
        "dob_helper": "உங்கள் பிறந்த தேதியைத் தேர்ந்தெடுக்கவும்",
        "gender_label": "பாலினம்",
        "male": "ஆண்", "female": "பெண்", "other": "மற்றவை",
        "phone_label": "தொலைபேசி எண்",
        "phone_helper": "நாட்டுக் குறியீட்டுடன் மொபைல் எண்",
        "email_label": "மின்னஞ்சல்",
        "email_helper": "விருப்பத்திற்குரியது, சந்திப்பு தகவல்களுக்கு",
        "consent": "சிகிச்சை மற்றும் சந்திப்பு சேவைகளுக்காக என் விவரங்களை மருத்துவமனை சேமிக்க ஒப்புக்கொள்கிறேன்.",
        "submit": "சமர்ப்பிக்கவும்",
    },
    "HINDI": {
        "title": "मरीज़ पंजीकरण",
        "intro": "पंजीकरण के लिए अपना विवरण भरें।",
        "name_label": "पूरा नाम",
        "name_helper": "पहचान पत्र के अनुसार",
        "dob_label": "जन्म तिथि",
        "dob_helper": "अपनी जन्म तिथि चुनें",
        "gender_label": "लिंग",
        "male": "पुरुष", "female": "महिला", "other": "अन्य",
        "phone_label": "फ़ोन नंबर",
        "phone_helper": "देश कोड सहित मोबाइल नंबर",
        "email_label": "ईमेल",
        "email_helper": "वैकल्पिक, अपॉइंटमेंट अपडेट के लिए",
        "consent": "मैं इलाज और अपॉइंटमेंट सेवाओं के लिए अस्पताल द्वारा मेरी जानकारी रखने से सहमत हूँ।",
        "submit": "जमा करें",
    },
    "TELUGU": {
        "title": "రోగి నమోదు",
        "intro": "నమోదు కోసం మీ వివరాలను నింపండి.",
        "name_label": "పూర్తి పేరు",
        "name_helper": "మీ గుర్తింపు కార్డులో ఉన్నట్లు",
        "dob_label": "పుట్టిన తేదీ",
        "dob_helper": "మీ పుట్టిన తేదీని ఎంచుకోండి",
        "gender_label": "లింగం",
        "male": "పురుషుడు", "female": "స్త్రీ", "other": "ఇతర",
        "phone_label": "ఫోన్ నంబర్",
        "phone_helper": "దేశ కోడ్‌తో మొబైల్ నంబర్",
        "email_label": "ఈమెయిల్",
        "email_helper": "ఐచ్ఛికం, అపాయింట్‌మెంట్ సమాచారం కోసం",
        "consent": "చికిత్స మరియు అపాయింట్‌మెంట్ సేవల కోసం నా వివరాలను ఆసుపత్రి భద్రపరచడానికి అంగీకరిస్తున్నాను.",
        "submit": "సమర్పించండి",
    },
    "MALAYALAM": {
        "title": "രോഗി രജിസ്ട്രേഷൻ",
        "intro": "രജിസ്റ്റർ ചെയ്യാൻ നിങ്ങളുടെ വിവരങ്ങൾ പൂരിപ്പിക്കുക.",
        "name_label": "മുഴുവൻ പേര്",
        "name_helper": "തിരിച്ചറിയൽ രേഖയിലുള്ളതുപോലെ",
        "dob_label": "ജനന തീയതി",
        "dob_helper": "നിങ്ങളുടെ ജനന തീയതി തിരഞ്ഞെടുക്കുക",
        "gender_label": "ലിംഗം",
        "male": "പുരുഷൻ", "female": "സ്ത്രീ", "other": "മറ്റുള്ളവ",
        "phone_label": "ഫോൺ നമ്പർ",
        "phone_helper": "രാജ്യ കോഡ് ഉൾപ്പെടെ മൊബൈൽ നമ്പർ",
        "email_label": "ഇമെയിൽ",
        "email_helper": "ഐച്ഛികം, അപ്പോയിന്റ്മെന്റ് വിവരങ്ങൾക്ക്",
        "consent": "ചികിത്സയ്ക്കും അപ്പോയിന്റ്മെന്റ് സേവനങ്ങൾക്കുമായി എന്റെ വിവരങ്ങൾ ആശുപത്രി സൂക്ഷിക്കാൻ ഞാൻ സമ്മതിക്കുന്നു.",
        "submit": "സമർപ്പിക്കുക",
    },
    "KANNADA": {
        "title": "ರೋಗಿ ನೋಂದಣಿ",
        "intro": "ನೋಂದಣಿಗಾಗಿ ನಿಮ್ಮ ವಿವರಗಳನ್ನು ಭರ್ತಿ ಮಾಡಿ.",
        "name_label": "ಪೂರ್ಣ ಹೆಸರು",
        "name_helper": "ನಿಮ್ಮ ಗುರುತಿನ ಚೀಟಿಯಲ್ಲಿರುವಂತೆ",
        "dob_label": "ಜನ್ಮ ದಿನಾಂಕ",
        "dob_helper": "ನಿಮ್ಮ ಜನ್ಮ ದಿನಾಂಕವನ್ನು ಆಯ್ಕೆಮಾಡಿ",
        "gender_label": "ಲಿಂಗ",
        "male": "ಪುರುಷ", "female": "ಮಹಿಳೆ", "other": "ಇತರೆ",
        "phone_label": "ಫೋನ್ ಸಂಖ್ಯೆ",
        "phone_helper": "ದೇಶದ ಕೋಡ್‌ನೊಂದಿಗೆ ಮೊಬೈಲ್ ಸಂಖ್ಯೆ",
        "email_label": "ಇಮೇಲ್",
        "email_helper": "ಐಚ್ಛಿಕ, ಅಪಾಯಿಂಟ್‌ಮೆಂಟ್ ಮಾಹಿತಿಗಾಗಿ",
        "consent": "ಚಿಕಿತ್ಸೆ ಮತ್ತು ಅಪಾಯಿಂಟ್‌ಮೆಂಟ್ ಸೇವೆಗಳಿಗಾಗಿ ನನ್ನ ವಿವರಗಳನ್ನು ಆಸ್ಪತ್ರೆ ಸಂಗ್ರಹಿಸಲು ನಾನು ಒಪ್ಪುತ್ತೇನೆ.",
        "submit": "ಸಲ್ಲಿಸಿ",
    },
    "URDU": {
        "title": "مریض کی رجسٹریشن",
        "intro": "رجسٹریشن کے لیے اپنی تفصیلات درج کریں۔",
        "name_label": "پورا نام",
        "name_helper": "شناختی کارڈ کے مطابق",
        "dob_label": "تاریخ پیدائش",
        "dob_helper": "اپنی تاریخ پیدائش منتخب کریں",
        "gender_label": "جنس",
        "male": "مرد", "female": "عورت", "other": "دیگر",
        "phone_label": "فون نمبر",
        "phone_helper": "ملک کے کوڈ کے ساتھ موبائل نمبر",
        "email_label": "ای میل",
        "email_helper": "اختیاری، اپائنٹمنٹ کی معلومات کے لیے",
        "consent": "میں علاج اور اپائنٹمنٹ کی خدمات کے لیے ہسپتال کو اپنی تفصیلات محفوظ کرنے کی اجازت دیتا/دیتی ہوں۔",
        "submit": "جمع کریں",
    },
}


def validate_translations() -> None:
    """Fails if any language is missing a key English has, or exceeds a Meta text limit."""
    english_keys = set(TEXT["ENGLISH"])
    problems = []
    for lang in LANGUAGE_CODES:
        entries = TEXT.get(lang, {})
        missing = english_keys - set(entries)
        if missing:
            problems.append(f"{lang}: missing {sorted(missing)}")
        for key, value in entries.items():
            limit = TEXT_LIMITS.get(key)
            if limit and len(value) > limit:
                problems.append(f"{lang}.{key}: {len(value)} chars > limit {limit}")
    if problems:
        raise ValueError("Registration Flow translations invalid:\n  " + "\n  ".join(problems))


def build_registration_flow(language: str) -> dict:
    """Returns the Flow JSON for one language."""
    validate_translations()
    t = TEXT[language]
    return {
        "version": FLOW_JSON_VERSION,
        "screens": [
            {
                "id": SCREEN_ID,
                "title": t["title"],
                "terminal": True,
                "success": True,
                # Values supplied when the form is sent (pre-fill and today's date).
                "data": {
                    "full_name": {"type": "string", "__example__": "Jacky K"},
                    "phone": {"type": "string", "__example__": "+919876543210"},
                    "email": {"type": "string", "__example__": "jacky@example.com"},
                    "max_date": {"type": "string", "__example__": "2026-12-02"},
                },
                "layout": {
                    "type": "SingleColumnLayout",
                    "children": [
                        {"type": "TextSubheading", "text": t["intro"]},
                        {
                            "type": "TextInput", "name": "full_name", "label": t["name_label"],
                            "input-type": "text", "required": True, "min-chars": 2, "max-chars": 80,
                            "helper-text": t["name_helper"], "init-value": "${data.full_name}",
                        },
                        {
                            "type": "DatePicker", "name": "date_of_birth", "label": t["dob_label"],
                            "required": True, "max-date": "${data.max_date}", "helper-text": t["dob_helper"],
                        },
                        {
                            "type": "RadioButtonsGroup", "name": "gender", "label": t["gender_label"], "required": True,
                            "data-source": [
                                {"id": "Male", "title": t["male"]},
                                {"id": "Female", "title": t["female"]},
                                {"id": "Other", "title": t["other"]},
                            ],
                        },
                        {
                            "type": "TextInput", "name": "phone", "label": t["phone_label"],
                            "input-type": "phone", "required": True,
                            "helper-text": t["phone_helper"], "init-value": "${data.phone}",
                        },
                        {
                            "type": "TextInput", "name": "email", "label": t["email_label"],
                            "input-type": "email", "required": False,
                            "helper-text": t["email_helper"], "init-value": "${data.email}",
                        },
                        {"type": "OptIn", "name": "consent", "label": t["consent"], "required": True},
                        {
                            "type": "Footer", "label": t["submit"],
                            "on-click-action": {
                                "name": "complete",
                                "payload": {
                                    "full_name": "${form.full_name}",
                                    "date_of_birth": "${form.date_of_birth}",
                                    "gender": "${form.gender}",
                                    "phone": "${form.phone}",
                                    "email": "${form.email}",
                                    "consent": "${form.consent}",
                                },
                            },
                        },
                    ],
                },
            }
        ],
    }


def flow_name(language: str) -> str:
    """Stable flow name on the WhatsApp Business Account, one per language."""
    return f"patient_registration_{LANGUAGE_CODES[language].lower()}"
