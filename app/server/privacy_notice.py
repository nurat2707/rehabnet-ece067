"""The privacy notice patients read before they consent (DPDP Act 2023 s.5-6, DPDP Rules 2025 rule 3), by language.

What rule 3 asks for: the personal data item by item, the purpose and the service it is used for, and how to withdraw
consent, use one's rights and complain to the Data Protection Board. Every statement here must stay true of the app:
when what the app stores or who can see it changes, change the text AND raise NOTICE_VERSION - every patient is then
asked again at their next sign-in.

The Hindi and Tamil texts were drafted with the app; have a fluent speaker check them before real patients use them.
The Act lets people ask for the notice in any of the 22 languages of the Eighth Schedule: add a language by adding an
entry to NOTICES with the same keys (app/tests/test_privacy.py checks that none is missing).
"""
from __future__ import annotations

from .config import privacy_contact

NOTICE_VERSION = "1.0"

NOTICES = {
    "en": dict(
        name="English",
        contact_default="your clinic's RehabNet administrator",
        title="Privacy notice and consent",
        intro="RehabNet helps you do the exercises your doctor prescribes, at home. To do that it needs some of your "
              "personal data. Please read what is collected and why, then decide.",
        sections=[
            dict(h="What we collect", items=[
                "Your name, username and year of birth.",
                "Your condition, as your doctor enters it, and the exercises and notes your doctor prescribes.",
                "Your exercise sessions: date, repetitions, joint movements measured from the camera, scores and feedback.",
                "Your sign-ins: time, network address and type of device, to keep your account safe.",
                "What you write in requests or complaints, and the person you nominate, if you name one."]),
            dict(h="Your camera", items=[
                "The video is processed on your own device. It is not sent to us or stored.",
                "If spoken feedback is on, some browsers use an online voice service to read the short feedback sentences aloud."]),
            dict(h="Why we use it", items=[
                "To count and check your repetitions and give you feedback.",
                "To show your doctor your progress, so that they can adjust your treatment.",
                "To keep your account and your records secure.",
                "We do not use it for advertising and we do not sell it."]),
            dict(h="Who can see it", items=[
                "Your own doctor sees your condition, exercises, sessions and scores.",
                "The administrator sees your name, your requests and the access log, not your scores or sessions.",
                "Every time someone opens your record, it is logged. You can see who opened it under My data."]),
            dict(h="How long we keep it", items=[
                "As long as your account is open.",
                "A session you or your doctor deletes disappears at once and is erased for good after one year. The same "
                "applies to your whole record when your account is closed. The law requires us to keep it for that year."]),
            dict(h="Your rights", items=[
                "Under My data you can download your data, ask for a correction, ask for erasure, name someone to act for "
                "you, and make a complaint. We answer within 90 days.",
                "You can withdraw your consent there at any time, as easily as you gave it. You then cannot record "
                "sessions, and your doctor can no longer open your record. If you do not agree again within a year, your record "
                "is erased.",
                "Contact: {contact}.",
                "If our answer does not settle your complaint, you can complain to the Data Protection Board of India."])],
        consent="I have read this notice and I agree that RehabNet uses my personal data for these purposes.",
        adult="I am 18 years old or older.",
        birth_label="Your year of birth",
        birth_help="RehabNet is only for adults.",
        agree="I agree",
        decline="Sign out",
        withdrawn="You withdrew your consent. RehabNet no longer uses your data. To exercise with RehabNet again, read the "
                  "notice and agree again."),
    "hi": dict(
        name="हिन्दी",
        contact_default="आपके क्लिनिक के RehabNet एडमिनिस्ट्रेटर",
        title="गोपनीयता सूचना और सहमति",
        intro="RehabNet आपके डॉक्टर द्वारा बताए गए व्यायाम घर पर करने में आपकी मदद करता है। इसके लिए आपका कुछ व्यक्तिगत डेटा "
              "चाहिए। कृपया पढ़ें कि कौन सा डेटा लिया जाता है और क्यों, फिर निर्णय लें।",
        sections=[
            dict(h="हम क्या डेटा लेते हैं", items=[
                "आपका नाम, यूज़रनेम और जन्म का वर्ष।",
                "आपकी बीमारी या समस्या, जैसा आपके डॉक्टर दर्ज करते हैं, और डॉक्टर के बताए व्यायाम और टिप्पणियाँ।",
                "आपके व्यायाम सत्र: तारीख, दोहराव की संख्या, कैमरे से मापी गई जोड़ों की गति, स्कोर और सुझाव।",
                "आपके साइन-इन: समय, नेटवर्क पता और डिवाइस का प्रकार, ताकि आपका खाता सुरक्षित रहे।",
                "अनुरोध या शिकायत में आप जो लिखते हैं, और यदि आप किसी को नामित करते हैं तो उस व्यक्ति की जानकारी।"]),
            dict(h="आपका कैमरा", items=[
                "वीडियो आपके अपने डिवाइस पर ही प्रोसेस होता है। वह हमें न भेजा जाता है, न सहेजा जाता है।",
                "यदि बोलकर सुझाव देना चालू है, तो कुछ ब्राउज़र छोटे सुझाव वाक्यों को पढ़कर सुनाने के लिए ऑनलाइन आवाज़ सेवा का उपयोग करते हैं।"]),
            dict(h="हम इसका उपयोग क्यों करते हैं", items=[
                "आपके दोहराव गिनने, उन्हें जाँचने और आपको सुझाव देने के लिए।",
                "आपके डॉक्टर को आपकी प्रगति दिखाने के लिए, ताकि वे आपका उपचार बदल सकें।",
                "आपके खाते और रिकॉर्ड को सुरक्षित रखने के लिए।",
                "हम इसका उपयोग विज्ञापन के लिए नहीं करते और इसे बेचते नहीं हैं।"]),
            dict(h="इसे कौन देख सकता है", items=[
                "आपके अपने डॉक्टर आपकी समस्या, व्यायाम, सत्र और स्कोर देखते हैं।",
                "एडमिनिस्ट्रेटर आपका नाम, आपके अनुरोध और एक्सेस लॉग देखते हैं, आपके स्कोर या सत्र नहीं।",
                "जब भी कोई आपका रिकॉर्ड खोलता है, वह दर्ज होता है। आप 'My data' में देख सकते हैं कि किसने खोला।"]),
            dict(h="हम इसे कब तक रखते हैं", items=[
                "जब तक आपका खाता खुला है।",
                "आप या आपके डॉक्टर जो सत्र हटाते हैं, वह तुरंत दिखना बंद हो जाता है और एक वर्ष बाद हमेशा के लिए मिटा दिया जाता है। खाता "
                "बंद होने पर पूरे रिकॉर्ड के साथ भी यही होता है। कानून के अनुसार हमें इसे उस एक वर्ष तक रखना होता है।"]),
            dict(h="आपके अधिकार", items=[
                "'My data' में आप अपना डेटा डाउनलोड कर सकते हैं, सुधार या मिटाने का अनुरोध कर सकते हैं, अपनी ओर से कार्य करने के लिए किसी को "
                "नामित कर सकते हैं और शिकायत कर सकते हैं। हम 90 दिनों के भीतर उत्तर देते हैं।",
                "आप वहीं कभी भी अपनी सहमति उतनी ही आसानी से वापस ले सकते हैं जितनी आसानी से दी थी। इसके बाद आप सत्र रिकॉर्ड नहीं कर "
                "पाएँगे और आपके डॉक्टर आपका रिकॉर्ड नहीं खोल पाएँगे। यदि आप एक वर्ष के भीतर दोबारा सहमति नहीं देते, तो आपका रिकॉर्ड मिटा दिया जाता है।",
                "संपर्क: {contact}.",
                "यदि हमारे उत्तर से आपकी शिकायत का समाधान नहीं होता, तो आप भारतीय डेटा संरक्षण बोर्ड से शिकायत कर सकते हैं।"])],
        consent="मैंने यह सूचना पढ़ ली है और मैं सहमत हूँ कि RehabNet इन उद्देश्यों के लिए मेरे व्यक्तिगत डेटा का उपयोग करे।",
        adult="मेरी आयु 18 वर्ष या उससे अधिक है।",
        birth_label="आपके जन्म का वर्ष",
        birth_help="RehabNet केवल वयस्कों के लिए है।",
        agree="मैं सहमत हूँ",
        decline="साइन आउट",
        withdrawn="आपने अपनी सहमति वापस ले ली है। RehabNet अब आपके डेटा का उपयोग नहीं करता। फिर से व्यायाम करने के लिए सूचना पढ़ें और "
                  "दोबारा सहमति दें।"),
    "ta": dict(
        name="தமிழ்",
        contact_default="உங்கள் மருத்துவமனையின் RehabNet நிர்வாகி",
        title="தனியுரிமை அறிவிப்பும் ஒப்புதலும்",
        intro="உங்கள் மருத்துவர் பரிந்துரைக்கும் பயிற்சிகளை வீட்டிலேயே செய்ய RehabNet உதவுகிறது. இதற்கு உங்கள் தனிப்பட்ட தரவு "
              "சில தேவை. எந்தத் தரவு, ஏன் சேகரிக்கப்படுகிறது என்பதைப் படித்துவிட்டு முடிவு செய்யுங்கள்.",
        sections=[
            dict(h="நாங்கள் சேகரிப்பவை", items=[
                "உங்கள் பெயர், பயனர்பெயர், பிறந்த ஆண்டு.",
                "உங்கள் மருத்துவர் பதிவு செய்யும் உங்கள் உடல்நிலை, அவர் பரிந்துரைக்கும் பயிற்சிகள் மற்றும் குறிப்புகள்.",
                "உங்கள் பயிற்சி அமர்வுகள்: தேதி, எண்ணிக்கை, கேமரா மூலம் அளவிடப்படும் மூட்டு அசைவுகள், மதிப்பெண்கள், கருத்துகள்.",
                "உங்கள் உள்நுழைவுகள்: நேரம், நெட்வொர்க் முகவரி, சாதன வகை. இவை உங்கள் கணக்கைப் பாதுகாக்க உதவுகின்றன.",
                "கோரிக்கை அல்லது புகாரில் நீங்கள் எழுதுவதும், நீங்கள் ஒருவரை நியமித்தால் அவரது விவரங்களும்."]),
            dict(h="உங்கள் கேமரா", items=[
                "வீடியோ உங்கள் சாதனத்திலேயே செயலாக்கப்படுகிறது. அது எங்களுக்கு அனுப்பப்படுவதும் இல்லை, சேமிக்கப்படுவதும் இல்லை.",
                "குரல் கருத்து இயக்கத்தில் இருந்தால், சில உலாவிகள் சிறிய கருத்து வாக்கியங்களை வாசிக்க ஆன்லைன் குரல் சேவையைப் பயன்படுத்துகின்றன."]),
            dict(h="ஏன் பயன்படுத்துகிறோம்", items=[
                "உங்கள் பயிற்சிகளை எண்ணவும், சரிபார்க்கவும், கருத்து தெரிவிக்கவும்.",
                "உங்கள் முன்னேற்றத்தை மருத்துவருக்குக் காட்டி, அவர் சிகிச்சையை மாற்றியமைக்க உதவவும்.",
                "உங்கள் கணக்கையும் பதிவுகளையும் பாதுகாக்கவும்.",
                "விளம்பரத்திற்கு இதைப் பயன்படுத்துவதில்லை, விற்பதும் இல்லை."]),
            dict(h="யார் பார்க்கலாம்", items=[
                "உங்கள் மருத்துவர் உங்கள் உடல்நிலை, பயிற்சிகள், அமர்வுகள், மதிப்பெண்களைப் பார்க்கிறார்.",
                "நிர்வாகி உங்கள் பெயர், கோரிக்கைகள், அணுகல் பதிவேட்டைப் பார்க்கிறார்; மதிப்பெண்களையோ அமர்வுகளையோ பார்ப்பதில்லை.",
                "உங்கள் பதிவை யாராவது திறக்கும் ஒவ்வொரு முறையும் அது பதிவாகிறது. யார் திறந்தார் என்பதை 'My data' பகுதியில் பார்க்கலாம்."]),
            dict(h="எவ்வளவு காலம் வைத்திருக்கிறோம்", items=[
                "உங்கள் கணக்கு திறந்திருக்கும் வரை.",
                "நீங்களோ உங்கள் மருத்துவரோ நீக்கும் அமர்வு உடனே மறைந்துவிடும்; ஓராண்டுக்குப் பிறகு நிரந்தரமாக அழிக்கப்படும். கணக்கு "
                "மூடப்பட்டால் முழுப் பதிவுக்கும் இதுவே பொருந்தும். அந்த ஓராண்டு வைத்திருக்கச் சட்டம் கோருகிறது."]),
            dict(h="உங்கள் உரிமைகள்", items=[
                "'My data' பகுதியில் உங்கள் தரவைப் பதிவிறக்கலாம், திருத்தவோ அழிக்கவோ கோரலாம், உங்கள் சார்பாகச் செயல்பட ஒருவரை "
                "நியமிக்கலாம், புகார் அளிக்கலாம். 90 நாட்களுக்குள் பதிலளிப்போம்.",
                "அங்கேயே எப்போது வேண்டுமானாலும், ஒப்புதல் அளித்த அதே எளிமையுடன் அதைத் திரும்பப் பெறலாம். அதன் பிறகு அமர்வுகளைப் "
                "பதிவு செய்ய முடியாது; உங்கள் மருத்துவரும் உங்கள் பதிவைத் திறக்க முடியாது. ஓராண்டுக்குள் மீண்டும் ஒப்புதல் அளிக்காவிட்டால், "
                "உங்கள் பதிவு அழிக்கப்படும்.",
                "தொடர்பு: {contact}.",
                "எங்கள் பதில் உங்கள் புகாரைத் தீர்க்காவிட்டால், இந்தியத் தரவுப் பாதுகாப்பு வாரியத்திடம் புகார் அளிக்கலாம்."])],
        consent="இந்த அறிவிப்பைப் படித்தேன். இந்த நோக்கங்களுக்காக RehabNet என் தனிப்பட்ட தரவைப் பயன்படுத்த ஒப்புக்கொள்கிறேன்.",
        adult="எனக்கு 18 வயது அல்லது அதற்கு மேல்.",
        birth_label="உங்கள் பிறந்த ஆண்டு",
        birth_help="RehabNet பெரியவர்களுக்கு மட்டுமே.",
        agree="ஒப்புக்கொள்கிறேன்",
        decline="வெளியேறு",
        withdrawn="உங்கள் ஒப்புதலைத் திரும்பப் பெற்றுவிட்டீர்கள். RehabNet இனி உங்கள் தரவைப் பயன்படுத்தாது. மீண்டும் பயிற்சி செய்ய, "
                  "அறிவிப்பைப் படித்து மீண்டும் ஒப்புதல் அளியுங்கள்."),
}


def notice() -> dict:
    """The notice in every language, with the contact person filled in."""
    contact = privacy_contact()

    def fill(n):
        who = contact or n["contact_default"]
        return dict(n, sections=[dict(h=sec["h"], items=[x.replace("{contact}", who) for x in sec["items"]])
                                 for sec in n["sections"]])
    return dict(version=NOTICE_VERSION, languages={k: fill(n) for k, n in NOTICES.items()})
