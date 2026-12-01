import json

META_CHOICES = {
    "दान": ("दान", "संकोच"),
    "कर्म": ("कर्म", "बहाना"),
    "ईमानदारी": ("ईमानदारी", "लालच"),
    "माता-पिता की सेवा": ("सेवा", "उपेक्षा"),
    "परोपकार": ("मदद", "दूरी"),
    "सत्य": ("सत्य", "झूठ"),
    "क्षमा": ("क्षमा", "क्रोध"),
    "अहंकार का अंत": ("विनम्रता", "अहंकार"),
    "समय का महत्व": ("समय", "टालमटोल"),
    "लोभ का परिणाम": ("संतोष", "लालच"),
    "गुरु का सम्मान": ("आदर", "उपेक्षा"),
    "मित्रता और विश्वास": ("विश्वास", "शंका"),
    "संतोष": ("संतोष", "अतृप्ति"),
    "जीवों पर दया": ("दया", "कठोरता"),
    "अतिथि सत्कार": ("सत्कार", "उपेक्षा"),
    "मीठी वाणी": ("वाणी", "कटुता"),
    "धैर्य": ("धैर्य", "जल्दबाजी"),
    "साहस": ("साहस", "डर"),
    "परिश्रम": ("मेहनत", "आलस्य"),
    "कृतज्ञता": ("कृतज्ञता", "भूल"),
    "विनम्रता": ("विनम्रता", "घमंड"),
    "एकता": ("एकता", "विभाजन"),
    "ईर्ष्या का त्याग": ("प्रेम", "ईर्ष्या"),
    "क्रोध पर संयम": ("संयम", "क्रोध"),
    "वचन निभाना": ("वचन", "वादाखिलाफी"),
    "भक्ति": ("भक्ति", "दिखावा"),
    "प्रकृति का सम्मान": ("संरक्षण", "लापरवाही"),
    "शिक्षा का महत्व": ("शिक्षा", "अज्ञान"),
    "बड़ों का आशीर्वाद": ("आशीर्वाद", "उपेक्षा"),
    "पश्चाताप": ("सुधार", "ज़िद"),
    "संयम": ("संयम", "अति"),
    "जल का सम्मान": ("संरक्षण", "व्यय"),
    "बेटियों का सम्मान": ("सम्मान", "भेदभाव"),
    "स्वच्छता": ("स्वच्छता", "लापरवाही"),
}


def upgrade_story(item: dict) -> dict:
    title = item.get("title", "").strip()
    meta = item.get("meta", "कर्म").strip()
    lines = [ln.strip() for ln in item.get("line_list", []) if ln.strip()]
    opt_a, opt_b = META_CHOICES.get(meta, ("सत्य", "भ्रम"))

    hook = f"गरुड़ पुराण की यह सीख '{title}' क्यों हर घर के लिए ज़रूरी है? जानिए इस कथा में।"
    moral = lines[-2] if len(lines) >= 2 else f"{meta} ही सच्चा मार्ग है।"
    body_lines = lines[1:-2] if len(lines) > 3 else lines

    new_lines = [hook]
    new_lines.extend(body_lines)
    new_lines.append(
        f"{moral} — आपका जवाब क्या है: {opt_a} या {opt_b}? 👇 कमेंट में लिखें।"
    )

    cta_line = f"आपका जवाब क्या है — {opt_a} या {opt_b}? 👇 नीचे लिखें।"
    new_caption = (
        f"सेव करके रखें:\n"
        f"1. {meta} — जीवन में {opt_a} को प्राथमिकता दें।\n"
        f"2. सही निर्णय — {moral}\n\n"
        f"{cta_line}\n\n"
        f"#गरुड़पुराण #कथा #सनातन #हिंदूधर्म #garudapuran #hindureels #सनातनधर्म"
    )

    return {
        "title": title,
        "meta": meta,
        "line_list": new_lines,
        "caption": new_caption,
        "pinned_comment": cta_line,
        "title_highlight": item.get("title_highlight") or opt_a,
    }


def main() -> None:
    with open("scripts.json", "r", encoding="utf-8") as f:
        data = json.load(f)

    upgraded = [upgrade_story(story) for story in data]

    with open("scripts.json", "w", encoding="utf-8") as f:
        json.dump(upgraded, f, ensure_ascii=False, indent=2)

    print(f"Successfully updated {len(upgraded)} stories in scripts.json")


if __name__ == "__main__":
    main()