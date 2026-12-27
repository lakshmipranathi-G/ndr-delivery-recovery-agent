"""
seed_demo.py — Populate the NDR Agent database with 50 complete
               multilingual demonstration conversations.

Usage:
    python seed_demo.py

Distribution:
    English   15  (en)
    Hinglish  15  (hinglish)
    Hindi     10  (hi)
    Tamil     10  (ta)

Each conversation has:
  - Realistic AWB / NDR data
  - Multiple customer + agent messages
  - Completed status (resolved / rto / opt_out / no_reply / open)
  - Outbound-call queue entries for no_reply conversations
  - DEMO tag in ndr_snapshot

The script is idempotent: re-running it will add only the rows
that are missing (identified by AWB prefix "DEMO-").
"""

from __future__ import annotations

import asyncio
import datetime
import sys
import uuid
from pathlib import Path

# ── make sure project root is importable ─────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent))

from sqlalchemy import select

from app.core.database import AsyncSessionLocal, engine
from app.models.db_models import (
    ActionRecord,
    ActionStatus,
    Conversation,
    ConversationStatus,
    Message,
    OutboundCallQueue,
    OutboundCallStatus,
)

UTC = datetime.timezone.utc


def _now(offset_hours: float = 0) -> datetime.datetime:
    return datetime.datetime.now(UTC) - datetime.timedelta(hours=offset_hours)


# ─────────────────────────────────────────────────────────────────────────────
#  Conversation definitions
#  Each entry = one complete conversation with full message history.
# ─────────────────────────────────────────────────────────────────────────────

CONVERSATIONS = [

    # ── ENGLISH (15) ─────────────────────────────────────────────────────────

    {
        "awb": "DEMO-EN-001", "language": "en", "brand": "FashionHub",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Priya Sharma", "city": "Mumbai", "pincode": "400001"},
        "items": [{"name": "Floral Kurti", "qty": 2, "sku": "FH-KRT-01"}],
        "messages": [
            ("agent",    "Hi Priya! 👋 Your FashionHub order (₹899) could not be delivered today. The courier couldn't reach you. Would you like to reschedule? Reply with a preferred date and time slot."),
            ("customer", "Oh sorry, I was at work. Can you deliver tomorrow morning?"),
            ("agent",    "Absolutely! I've rescheduled your delivery for tomorrow, 8 AM–12 PM. Your Floral Kurti (×2) will arrive then. Please keep ₹899 ready. 😊"),
            ("customer", "Perfect, thank you!"),
            ("agent",    "You're welcome! Your delivery is confirmed for tomorrow morning. 🚚"),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-EN-002", "language": "en", "brand": "TechZone",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "Rahul Verma", "city": "Delhi", "pincode": "110001"},
        "items": [{"name": "Wireless Earbuds", "qty": 1, "sku": "TZ-EAR-22"}],
        "messages": [
            ("agent",    "Hello Rahul! Your TechZone order (Wireless Earbuds) couldn't be delivered — the address on file seems incomplete. Could you provide the full address with flat number, landmark, and pincode?"),
            ("customer", "Yes, sorry! It's Flat 4B, Sunrise Apartments, Near City Mall, Connaught Place, Delhi — 110001."),
            ("agent",    "Thanks! I've updated the delivery address to: Flat 4B, Sunrise Apartments, Near City Mall, Connaught Place, Delhi 110001. Rescheduling for tomorrow."),
            ("customer", "Great, appreciate the quick help."),
            ("agent",    "Happy to help! Your Wireless Earbuds will be delivered to the new address tomorrow. 🎧"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-EN-003", "language": "en", "brand": "HomeCraft",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Anjali Patel", "city": "Ahmedabad", "pincode": "380001"},
        "items": [{"name": "Ceramic Dinner Set", "qty": 1, "sku": "HC-DIN-07"}],
        "messages": [
            ("agent",    "Hi Anjali! Your HomeCraft Ceramic Dinner Set (₹1,499) is out for delivery but the courier noted you didn't have the exact change ready. Would you like to switch to online payment to avoid this issue?"),
            ("customer", "Yes please, I'd prefer to pay online."),
            ("agent",    "Done! I've switched your order to prepaid. You'll receive a payment link shortly. Once paid, delivery will be reattempted today."),
            ("customer", "Payment done."),
            ("agent",    "Confirmed! 🎉 Your Ceramic Dinner Set will be delivered today. Thank you for switching to prepaid!"),
        ],
        "outcome": "prepaid",
    },
    {
        "awb": "DEMO-EN-004", "language": "en", "brand": "BookWorld",
        "reason_code": "CUSTOMER_REFUSED", "payment_mode": "COD",
        "status": "rto",
        "customer": {"name": "Vikram Singh", "city": "Jaipur", "pincode": "302001"},
        "items": [{"name": "MBA Reference Pack", "qty": 1, "sku": "BW-MBA-05"}],
        "messages": [
            ("agent",    "Hello Vikram! Our courier noted that you refused the BookWorld delivery today. Is everything okay with the order?"),
            ("customer", "I didn't order this. Someone must have ordered in my name."),
            ("agent",    "I understand — that's concerning. I'll initiate a Return-to-Origin (RTO) for this package. The order will be cancelled and no charge applied. You're safe. 🔒"),
            ("customer", "Thank you, please cancel it."),
            ("agent",    "Done. RTO initiated. The package will be returned. No payment due from you. ✅"),
        ],
        "outcome": "rto",
    },
    {
        "awb": "DEMO-EN-005", "language": "en", "brand": "SportsFit",
        "reason_code": "FUTURE_DELIVERY_REQUESTED", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Meera Krishnan", "city": "Chennai", "pincode": "600001"},
        "items": [{"name": "Yoga Mat + Block Set", "qty": 1, "sku": "SF-YOG-11"}],
        "messages": [
            ("agent",    "Hi Meera! Your SportsFit Yoga Mat + Block Set is ready but you requested a future delivery date earlier. What date works for you?"),
            ("customer", "Next Saturday afternoon please."),
            ("agent",    "Scheduled for next Saturday, 12 PM–4 PM. Keep ₹1,199 ready. See you then! 🧘"),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-EN-006", "language": "en", "brand": "GadgetPro",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "no_reply",
        "customer": {"name": "Arjun Nair", "city": "Kochi", "pincode": "682001"},
        "items": [{"name": "Smart Watch", "qty": 1, "sku": "GP-SWT-33"}],
        "messages": [
            ("agent", "Hi Arjun! Your GadgetPro Smart Watch couldn't be delivered as you weren't reachable. Reply to reschedule. We'll hold it for 48 hours."),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-EN-007", "language": "en", "brand": "KidsJoy",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Sunita Rao", "city": "Hyderabad", "pincode": "500001"},
        "items": [{"name": "LEGO Creator Set", "qty": 1, "sku": "KJ-LEG-19"}],
        "messages": [
            ("agent",    "Hello! Your KidsJoy order couldn't be delivered due to an address issue. Can you confirm the full address?"),
            ("customer", "Plot 12, Banjara Hills, Road No. 2, Hyderabad 500034."),
            ("agent",    "Updated! Delivery rescheduled to tomorrow. Your little one will love the LEGO set! 🧱"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-EN-008", "language": "en", "brand": "PharmaPlus",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "escalated",
        "customer": {"name": "Dr. Ramesh Kumar", "city": "Pune", "pincode": "411001"},
        "items": [{"name": "Diabetic Care Kit", "qty": 2, "sku": "PP-DIA-04"}],
        "messages": [
            ("agent",    "Hello Dr. Kumar! Your PharmaPlus Diabetic Care Kit (×2) couldn't be delivered today. This is a time-sensitive medical order. Please reply ASAP to reschedule."),
            ("customer", "I need to speak to a human agent immediately. This is urgent."),
            ("agent",    "Absolutely understood. I'm escalating this to our senior support team right now. You'll receive a callback within 30 minutes. 📞"),
        ],
        "outcome": "escalated",
    },
    {
        "awb": "DEMO-EN-009", "language": "en", "brand": "FoodieBox",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "opt_out",
        "customer": {"name": "Kavya Reddy", "city": "Bangalore", "pincode": "560001"},
        "items": [{"name": "Gourmet Snack Box", "qty": 3, "sku": "FB-SNK-02"}],
        "messages": [
            ("agent",    "Hi Kavya! Your FoodieBox Gourmet Snack Box (×3) couldn't be delivered as exact change wasn't available. Would you like to switch to online payment?"),
            ("customer", "STOP. Don't message me again."),
            ("agent",    "Understood. You've been unsubscribed from all delivery notifications. We're sorry for the inconvenience. 🙏"),
        ],
        "outcome": "opt_out",
    },
    {
        "awb": "DEMO-EN-010", "language": "en", "brand": "LuxuryLinen",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "no_reply",
        "customer": {"name": "Rohit Malhotra", "city": "Chandigarh", "pincode": "160001"},
        "items": [{"name": "Egyptian Cotton Bedsheet Set", "qty": 1, "sku": "LL-BED-08"}],
        "messages": [
            ("agent", "Hi Rohit! Your LuxuryLinen Egyptian Cotton Bedsheet Set is waiting. We tried delivery but couldn't reach you. Reply to reschedule within 48 hours."),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-EN-011", "language": "en", "brand": "AutoParts",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "Deepak Chandra", "city": "Nagpur", "pincode": "440001"},
        "items": [{"name": "Car Dash Camera", "qty": 1, "sku": "AP-CAM-16"}],
        "messages": [
            ("agent",    "Hello! Your AutoParts Car Dash Camera couldn't be delivered — building number is missing. Please share the complete address."),
            ("customer", "Shop 3, Ground Floor, Sitabuldi Main Rd, Nagpur 440012."),
            ("agent",    "Perfect! Address updated. Delivery rescheduled for tomorrow 10 AM–2 PM. 🚗"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-EN-012", "language": "en", "brand": "PetCare",
        "reason_code": "FUTURE_DELIVERY_REQUESTED", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Nisha Kapoor", "city": "Lucknow", "pincode": "226001"},
        "items": [{"name": "Premium Dog Food (5kg)", "qty": 2, "sku": "PC-DOG-03"}],
        "messages": [
            ("agent",    "Hi Nisha! Your PetCare Premium Dog Food order is ready. You previously requested a future date — which day works best?"),
            ("customer", "Monday morning please, before 10."),
            ("agent",    "Scheduled for Monday 8 AM–10 AM! Your furry friend won't go hungry 🐕 Keep ₹2,399 ready."),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-EN-013", "language": "en", "brand": "ElectroHub",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "no_reply",
        "customer": {"name": "Suresh Pillai", "city": "Thiruvananthapuram", "pincode": "695001"},
        "items": [{"name": "Laptop Stand", "qty": 1, "sku": "EH-LAP-55"}],
        "messages": [
            ("agent", "Hello Suresh! Your ElectroHub Laptop Stand couldn't be delivered as you weren't home. Please reply with a convenient time for redelivery."),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-EN-014", "language": "en", "brand": "GreenGrocer",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Pooja Desai", "city": "Surat", "pincode": "395001"},
        "items": [{"name": "Organic Vegetable Hamper", "qty": 1, "sku": "GG-VEG-21"}],
        "messages": [
            ("agent",    "Hi Pooja! Your GreenGrocer Organic Vegetable Hamper (₹699) is out for delivery but the courier noted you need exact change. Would you like to pay online to avoid the hassle?"),
            ("customer", "Yes, that's easier. How do I pay?"),
            ("agent",    "I've switched your order to prepaid and sent a payment link to your registered number. Once paid, delivery will be completed today. 🥦"),
            ("customer", "Paid!"),
            ("agent",    "Confirmed! Your fresh vegetables are on the way. Healthy eating! 🌱"),
        ],
        "outcome": "prepaid",
    },
    {
        "awb": "DEMO-EN-015", "language": "en", "brand": "StyleKings",
        "reason_code": "CUSTOMER_REFUSED", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "Aakash Gupta", "city": "Kolkata", "pincode": "700001"},
        "items": [{"name": "Men's Formal Suit", "qty": 1, "sku": "SK-SUT-44"}],
        "messages": [
            ("agent",    "Hello Aakash! Our records show your StyleKings Men's Formal Suit delivery was refused today. Was there an issue with the product?"),
            ("customer", "The colour looked different in the app. I expected navy blue but it looked black."),
            ("agent",    "I'm sorry for the confusion! This is indeed Navy Blue #2 — it can appear darker in certain lighting. Would you like to accept the delivery and receive a ₹200 coupon, or return it?"),
            ("customer", "Okay I'll accept it. And yes please to the coupon."),
            ("agent",    "Perfect! Delivery reconfirmed for today. Your ₹200 coupon has been applied to your account. Enjoy the suit! 🤵"),
        ],
        "outcome": "reattempt",
    },

    # ── HINGLISH (15) ────────────────────────────────────────────────────────

    {
        "awb": "DEMO-HI-G-001", "language": "hinglish", "brand": "FashionHub",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Ravi Kumar", "city": "Delhi", "pincode": "110005"},
        "items": [{"name": "Casual Jacket", "qty": 1, "sku": "FH-JAC-10"}],
        "messages": [
            ("agent",    "Namaste Ravi bhai! 👋 Aapka FashionHub Casual Jacket aaj deliver nahi ho saka — aap ghar pe nahi mile. Kab chahiye delivery? Morning ya evening?"),
            ("customer", "Yaar kal subah 9 baje ke baad chahiye."),
            ("agent",    "Perfect! Kal subah 9-1 baje ke beech delivery schedule kar diya hai. ₹899 ready rakhna. 🧥"),
            ("customer", "Done bhai, thanks!"),
            ("agent",    "Koi baat nahi! Kal milta hai. 🚚"),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-HI-G-002", "language": "hinglish", "brand": "TechZone",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "Pooja Mishra", "city": "Lucknow", "pincode": "226003"},
        "items": [{"name": "Bluetooth Speaker", "qty": 1, "sku": "TZ-SPK-07"}],
        "messages": [
            ("agent",    "Hi Pooja ji! Aapka TechZone Bluetooth Speaker deliver nahi hua — address incomplete tha. Full address de sakte ho?"),
            ("customer", "Haan! D-12, Gomti Nagar, Phase 2, Lucknow 226010."),
            ("agent",    "Updated! Kal tak deliver ho jayega naye address pe. Speaker ready hai! 🔊"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-HI-G-003", "language": "hinglish", "brand": "HomeCraft",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Amit Sharma", "city": "Jaipur", "pincode": "302015"},
        "items": [{"name": "Stainless Steel Cookware Set", "qty": 1, "sku": "HC-CWR-05"}],
        "messages": [
            ("agent",    "Hello Amit bhai! Courier bata raha hai ki exact change nahi tha — ₹2,199 ke liye. Online payment kar sakte ho? Easy rahega."),
            ("customer", "Haan bhai kar leta hun, link bhejo."),
            ("agent",    "Done! Payment link SMS pe bhej diya. Pay karte hi aaj delivery ho jayegi. 🍳"),
            ("customer", "Payment ho gayi."),
            ("agent",    "Super! Cookware set raste mein hai. Aaj aayega! 👨‍🍳"),
        ],
        "outcome": "prepaid",
    },
    {
        "awb": "DEMO-HI-G-004", "language": "hinglish", "brand": "BookWorld",
        "reason_code": "CUSTOMER_REFUSED", "payment_mode": "COD",
        "status": "rto",
        "customer": {"name": "Sahil Khan", "city": "Mumbai", "pincode": "400050"},
        "items": [{"name": "JEE Advanced Guide Set", "qty": 1, "sku": "BW-JEE-12"}],
        "messages": [
            ("agent",    "Sahil bhai, delivery refuse ki — koi problem hai kya order mein?"),
            ("customer", "Maine order nahi kiya tha yaar, kisi ne mere naam pe kar diya."),
            ("agent",    "Samajh gaya! Foran RTO kar raha hun — package wapas jayega, koi charge nahi hoga tumhare pe. 🔒"),
            ("customer", "Theek hai, thanks."),
            ("agent",    "Done! RTO initiate ho gaya. Tension mat lo. ✅"),
        ],
        "outcome": "rto",
    },
    {
        "awb": "DEMO-HI-G-005", "language": "hinglish", "brand": "SportsFit",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "Neha Joshi", "city": "Pune", "pincode": "411004"},
        "items": [{"name": "Running Shoes (Size 7)", "qty": 1, "sku": "SF-SHO-29"}],
        "messages": [
            ("agent",    "Hi Neha! Aapka SportsFit Running Shoes deliver nahi hua — aap mile nahi courier ko. Kab convenient hai?"),
            ("customer", "Aaj evening 6 ke baad kar sakte ho?"),
            ("agent",    "Haan! Aaj shaam 6-9 baje ke beech delivery reschedule kar diya. Ready raho! 👟"),
            ("customer", "Perfect thanks!"),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-HI-G-006", "language": "hinglish", "brand": "GadgetPro",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Ankur Verma", "city": "Noida", "pincode": "201301"},
        "items": [{"name": "Power Bank 20000mAh", "qty": 2, "sku": "GP-PWR-18"}],
        "messages": [
            ("agent",    "Ankur bhai! Power Bank delivery mein address issue aaya. Sector number aur flat batao?"),
            ("customer", "Sector 62, Block C, Flat 304, Noida 201309."),
            ("agent",    "Perfect! Naya address save kar diya. Kal delivery hogi. ₹1,599 ready rakhna dono ke liye. ⚡"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-HI-G-007", "language": "hinglish", "brand": "KidsJoy",
        "reason_code": "FUTURE_DELIVERY_REQUESTED", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Preethi Nair", "city": "Kochi", "pincode": "682011"},
        "items": [{"name": "Remote Control Car", "qty": 1, "sku": "KJ-CAR-33"}],
        "messages": [
            ("agent",    "Hi Preethi! Aapne future date maangi thi delivery ke liye — RC Car ready hai. Kab deliver karein?"),
            ("customer", "Itvar ko please, bacha school se aaya hoga tab."),
            ("agent",    "Sunday delivery confirm! Bacha khush hoga 🚗 ₹799 ready rakhna."),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-HI-G-008", "language": "hinglish", "brand": "PharmaPlus",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "no_reply",
        "customer": {"name": "Girish Patel", "city": "Vadodara", "pincode": "390001"},
        "items": [{"name": "Blood Pressure Monitor", "qty": 1, "sku": "PP-BPM-06"}],
        "messages": [
            ("agent", "Namaste Girish ji! Aapka Blood Pressure Monitor deliver nahi hua — aap mile nahi. Reply karo jaldi, 48 ghante mein reschedule karna hai."),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-HI-G-009", "language": "hinglish", "brand": "FoodieBox",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Tanveer Ahmed", "city": "Hyderabad", "pincode": "500004"},
        "items": [{"name": "Biryani Spice Kit", "qty": 2, "sku": "FB-BIR-09"}],
        "messages": [
            ("agent",    "Tanveer bhai! Biryani Spice Kit ×2 ke liye ₹498 chahiye the, change nahi tha. Online pay karo?"),
            ("customer", "Haan bhai karta hun abhi."),
            ("agent",    "Fantastic! Payment link bheja. Done hote hi aaj hi deliver kar denge. Biryani ready karo! 🍛"),
            ("customer", "Done!"),
            ("agent",    "Delivery raste mein hai. Enjoy! 😋"),
        ],
        "outcome": "prepaid",
    },
    {
        "awb": "DEMO-HI-G-010", "language": "hinglish", "brand": "LuxuryLinen",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "no_reply",
        "customer": {"name": "Divya Singh", "city": "Bhopal", "pincode": "462001"},
        "items": [{"name": "Silk Pillowcase Set", "qty": 1, "sku": "LL-PIL-14"}],
        "messages": [
            ("agent", "Hi Divya! Aapka Silk Pillowcase Set deliver nahi hua — aap ghar pe nahi thi. Jaldi reply karo — 48 ghante mein reschedule karna padega."),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-HI-G-011", "language": "hinglish", "brand": "AutoParts",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "Manish Dubey", "city": "Allahabad", "pincode": "211001"},
        "items": [{"name": "Car Seat Cover Set", "qty": 1, "sku": "AP-CSC-22"}],
        "messages": [
            ("agent",    "Manish bhai! Car Seat Cover aaj deliver nahi ho saka. Kab chahiye — kal subah ya dopahar?"),
            ("customer", "Kal subah 11 baje acha rahega."),
            ("agent",    "Kal 10-2 delivery scheduled. 🚗 Ready raho!"),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-HI-G-012", "language": "hinglish", "brand": "PetCare",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Ritu Sharma", "city": "Faridabad", "pincode": "121001"},
        "items": [{"name": "Cat Food Premium (3kg)", "qty": 2, "sku": "PC-CAT-11"}],
        "messages": [
            ("agent",    "Ritu ji! Cat Food delivery mein address confusion thi. Pura address de do?"),
            ("customer", "H.No 456, Sector 15, NIT, Faridabad 121001."),
            ("agent",    "Updated! Kal aayega billi ka khana 😸 ₹1,199 ready rakhna."),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-HI-G-013", "language": "hinglish", "brand": "ElectroHub",
        "reason_code": "CUSTOMER_REFUSED", "payment_mode": "COD",
        "status": "rto",
        "customer": {"name": "Farhan Qureshi", "city": "Agra", "pincode": "282001"},
        "items": [{"name": "LED Desk Lamp", "qty": 1, "sku": "EH-LMP-41"}],
        "messages": [
            ("agent",    "Farhan bhai, delivery refuse ki — koi issue hai?"),
            ("customer", "Yaar quality achhi nahi lagi, wapas karna chahta hun."),
            ("agent",    "Understood! RTO initiate kar diya — full refund process hoga 5-7 din mein. 💸"),
        ],
        "outcome": "rto",
    },
    {
        "awb": "DEMO-HI-G-014", "language": "hinglish", "brand": "GreenGrocer",
        "reason_code": "FUTURE_DELIVERY_REQUESTED", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "Swati Kulkarni", "city": "Nashik", "pincode": "422001"},
        "items": [{"name": "Organic Fruit Basket", "qty": 1, "sku": "GG-FRT-07"}],
        "messages": [
            ("agent",    "Swati ji! Fruit basket ke liye future date maangi thi. Kab chahiye?"),
            ("customer", "Weekend pe please, Saturday subah."),
            ("agent",    "Saturday 8-12 AM delivery confirm! Fresh fruits aayenge 🍎 ₹899 ready rakhna."),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-HI-G-015", "language": "hinglish", "brand": "StyleKings",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "opt_out",
        "customer": {"name": "Kabir Malhotra", "city": "Chandigarh", "pincode": "160022"},
        "items": [{"name": "Denim Jacket", "qty": 1, "sku": "SK-DEN-30"}],
        "messages": [
            ("agent",    "Kabir bhai! Denim jacket ke liye ₹1,299 ka change nahi tha. Online pay kar sakte ho?"),
            ("customer", "STOP. Mujhe message mat karo."),
            ("agent",    "Theek hai. Aapko unsubscribe kar diya. Koi aur message nahi aayega. 🙏"),
        ],
        "outcome": "opt_out",
    },

    # ── HINDI (10) ───────────────────────────────────────────────────────────

    {
        "awb": "DEMO-HI-001", "language": "hi", "brand": "FashionHub",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "सुनीता देवी", "city": "Patna", "pincode": "800001"},
        "items": [{"name": "कॉटन साड़ी", "qty": 2, "sku": "FH-SAR-04"}],
        "messages": [
            ("agent",    "नमस्ते सुनीता जी! 👋 आपका FashionHub ऑर्डर (कॉटन साड़ी ×2, ₹1,599) आज डिलीवर नहीं हो सका — कूरियर आपसे संपर्क नहीं कर सका। कृपया पुनः डिलीवरी के लिए तारीख और समय बताएं।"),
            ("customer", "कल सुबह 10 बजे के बाद ठीक रहेगा।"),
            ("agent",    "बिल्कुल! कल सुबह 10 बजे से 2 बजे के बीच डिलीवरी निर्धारित कर दी गई है। ₹1,599 नकद तैयार रखें। 😊"),
            ("customer", "धन्यवाद!"),
            ("agent",    "आपका स्वागत है! कल डिलीवरी होगी। 🚚"),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-HI-002", "language": "hi", "brand": "TechZone",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "राजेश यादव", "city": "वाराणसी", "pincode": "221001"},
        "items": [{"name": "स्मार्टफोन केस", "qty": 3, "sku": "TZ-CAS-09"}],
        "messages": [
            ("agent",    "नमस्ते राजेश जी! आपका TechZone स्मार्टफोन केस ऑर्डर पते की समस्या के कारण डिलीवर नहीं हो सका। कृपया पूरा पता बताएं।"),
            ("customer", "मकान नंबर 45, शिवपुरी कॉलोनी, लंका, वाराणसी - 221005।"),
            ("agent",    "धन्यवाद! पता अपडेट कर दिया गया है। कल तक डिलीवरी हो जाएगी। 📦"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-HI-003", "language": "hi", "brand": "HomeCraft",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "प्रिया सिंह", "city": "लखनऊ", "pincode": "226001"},
        "items": [{"name": "प्रेशर कुकर सेट", "qty": 1, "sku": "HC-PRE-13"}],
        "messages": [
            ("agent",    "नमस्ते प्रिया जी! प्रेशर कुकर सेट (₹1,299) के लिए सटीक राशि तैयार नहीं थी। क्या आप ऑनलाइन भुगतान करना चाहेंगी?"),
            ("customer", "हाँ, ऑनलाइन बेहतर रहेगा।"),
            ("agent",    "बढ़िया! भुगतान लिंक आपके नंबर पर भेज दिया गया है। भुगतान होते ही आज डिलीवरी हो जाएगी। 🍳"),
            ("customer", "भुगतान हो गया।"),
            ("agent",    "शानदार! कुकर सेट रास्ते में है। 🎉"),
        ],
        "outcome": "prepaid",
    },
    {
        "awb": "DEMO-HI-004", "language": "hi", "brand": "BookWorld",
        "reason_code": "CUSTOMER_REFUSED", "payment_mode": "COD",
        "status": "rto",
        "customer": {"name": "अमित कुमार", "city": "कानपुर", "pincode": "208001"},
        "items": [{"name": "UPSC अध्ययन सामग्री", "qty": 1, "sku": "BW-UPS-08"}],
        "messages": [
            ("agent",    "नमस्ते अमित जी! UPSC अध्ययन सामग्री की डिलीवरी अस्वीकार की गई। क्या कोई समस्या है?"),
            ("customer", "मैंने यह ऑर्डर नहीं किया था। वापस कर दें।"),
            ("agent",    "समझ गए। RTO प्रक्रिया शुरू कर दी गई है। कोई शुल्क नहीं लगेगा। ✅"),
        ],
        "outcome": "rto",
    },
    {
        "awb": "DEMO-HI-005", "language": "hi", "brand": "SportsFit",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "COD",
        "status": "no_reply",
        "customer": {"name": "मोहन लाल", "city": "जोधपुर", "pincode": "342001"},
        "items": [{"name": "क्रिकेट किट", "qty": 1, "sku": "SF-CRI-15"}],
        "messages": [
            ("agent", "नमस्ते मोहन जी! आपका SportsFit क्रिकेट किट डिलीवर नहीं हो सका। 48 घंटे में जवाब दें, अन्यथा ऑर्डर वापस हो जाएगा।"),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-HI-006", "language": "hi", "brand": "GadgetPro",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "सरिता पाण्डेय", "city": "भोपाल", "pincode": "462003"},
        "items": [{"name": "वायरलेस माउस", "qty": 1, "sku": "GP-MSE-27"}],
        "messages": [
            ("agent",    "नमस्ते सरिता जी! वायरलेस माउस डिलीवरी में पते की गड़बड़ी हुई। पूरा पता बताएं।"),
            ("customer", "क्वार्टर नंबर 12, एमपी नगर, ज़ोन 2, भोपाल 462011।"),
            ("agent",    "धन्यवाद! पता अपडेट हो गया। कल डिलीवरी होगी। 🖱️"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-HI-007", "language": "hi", "brand": "KidsJoy",
        "reason_code": "FUTURE_DELIVERY_REQUESTED", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "नेहा गुप्ता", "city": "इंदौर", "pincode": "452001"},
        "items": [{"name": "बोर्ड गेम सेट", "qty": 1, "sku": "KJ-BRD-22"}],
        "messages": [
            ("agent",    "नमस्ते नेहा जी! बोर्ड गेम सेट तैयार है। आप किस दिन डिलीवरी चाहती हैं?"),
            ("customer", "रविवार को दोपहर में आए।"),
            ("agent",    "रविवार दोपहर 12-4 बजे डिलीवरी निर्धारित की गई। ₹699 तैयार रखें। 🎲"),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-HI-008", "language": "hi", "brand": "PharmaPlus",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "no_reply",
        "customer": {"name": "विकास मेहता", "city": "नागपुर", "pincode": "440010"},
        "items": [{"name": "थायराइड टेस्ट किट", "qty": 1, "sku": "PP-THY-03"}],
        "messages": [
            ("agent", "नमस्ते विकास जी! आपका थायराइड टेस्ट किट डिलीवर नहीं हो सका। यह एक महत्वपूर्ण मेडिकल ऑर्डर है — जल्द उत्तर दें।"),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-HI-009", "language": "hi", "brand": "FoodieBox",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "opt_out",
        "customer": {"name": "अंकिता शर्मा", "city": "जयपुर", "pincode": "302017"},
        "items": [{"name": "मिठाई बॉक्स (500g)", "qty": 2, "sku": "FB-SWT-16"}],
        "messages": [
            ("agent",    "नमस्ते अंकिता जी! मिठाई बॉक्स ×2 के लिए ₹699 का सटीक नोट नहीं था। क्या ऑनलाइन भुगतान करना चाहेंगी?"),
            ("customer", "STOP। कोई मैसेज नहीं चाहिए।"),
            ("agent",    "समझ गए। आपको सभी सूचनाओं से हटा दिया गया है। 🙏"),
        ],
        "outcome": "opt_out",
    },
    {
        "awb": "DEMO-HI-010", "language": "hi", "brand": "LuxuryLinen",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "रमेश चंद्र", "city": "आगरा", "pincode": "282005"},
        "items": [{"name": "कश्मीरी शॉल", "qty": 1, "sku": "LL-SHL-19"}],
        "messages": [
            ("agent",    "नमस्ते रमेश जी! कश्मीरी शॉल की डिलीवरी नहीं हो सकी। कब सुविधाजनक होगा?"),
            ("customer", "कल शाम 5 बजे के बाद।"),
            ("agent",    "कल शाम 5-8 बजे डिलीवरी निर्धारित है। उच्च गुणवत्ता की शॉल आपके दरवाजे पर! 🧣"),
        ],
        "outcome": "reattempt",
    },

    # ── TAMIL (10) ───────────────────────────────────────────────────────────

    {
        "awb": "DEMO-TA-001", "language": "ta", "brand": "FashionHub",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "முருகேசன்", "city": "Chennai", "pincode": "600002"},
        "items": [{"name": "வேட்டி செட்", "qty": 2, "sku": "FH-VET-01"}],
        "messages": [
            ("agent",    "வணக்கம் முருகேசன்! 👋 உங்கள் FashionHub வேட்டி செட் (×2, ₹1,299) இன்று டெலிவரி ஆகவில்லை. எந்த நாளில், எந்த நேரத்தில் டெலிவரி வேண்டும்?"),
            ("customer", "நாளை காலை 10 மணிக்கு சரியாக இருக்கும்."),
            ("agent",    "சரி! நாளை காலை 10 மணி முதல் 2 மணி வரை டெலிவரி திட்டமிடப்பட்டுள்ளது. ₹1,299 தயாராக வைத்திருங்கள். 😊"),
            ("customer", "நன்றி!"),
            ("agent",    "வரவேற்கிறோம்! நாளை டெலிவரி நடக்கும். 🚚"),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-TA-002", "language": "ta", "brand": "TechZone",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "கவிதா லட்சுமி", "city": "Coimbatore", "pincode": "641001"},
        "items": [{"name": "ஸ்மார்ட்போன் ஷார்ஜர்", "qty": 1, "sku": "TZ-CHR-14"}],
        "messages": [
            ("agent",    "வணக்கம் கவிதா! உங்கள் TechZone ஷார்ஜர் முகவரி சிக்கல் காரணமாக டெலிவரி ஆகவில்லை. முழு முகவரி தயவுசெய்து தரவும்."),
            ("customer", "எண் 24, கோவை மெயின் ரோடு, ராம்நகர், கோயம்புத்தூர் 641009."),
            ("agent",    "நன்றி! முகவரி புதுப்பிக்கப்பட்டது. நாளை டெலிவரி நடக்கும். 🔌"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-TA-003", "language": "ta", "brand": "HomeCraft",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "செல்வராஜ்", "city": "Madurai", "pincode": "625001"},
        "items": [{"name": "மண் பாத்திரம் செட்", "qty": 1, "sku": "HC-CLY-07"}],
        "messages": [
            ("agent",    "வணக்கம் செல்வராஜ்! மண் பாத்திரம் செட் (₹899) க்கு சரியான தொகை இல்லாமல் போனது. ஆன்லைன் பேமெண்ட் செய்வீர்களா?"),
            ("customer", "ஆமாம், ஆன்லைன்ல பண்ணுவேன்."),
            ("agent",    "நன்று! பேமெண்ட் லிங்க் உங்கள் நம்பரில் அனுப்பப்பட்டது. பேமெண்ட் முடிந்தவுடன் இன்றே டெலிவரி நடக்கும். 🏺"),
            ("customer", "பேமெண்ட் ஆகிவிட்டது."),
            ("agent",    "பாராட்டுகள்! பாத்திரம் வழியில் உள்ளது. 🎉"),
        ],
        "outcome": "prepaid",
    },
    {
        "awb": "DEMO-TA-004", "language": "ta", "brand": "BookWorld",
        "reason_code": "CUSTOMER_REFUSED", "payment_mode": "COD",
        "status": "rto",
        "customer": {"name": "பாலகணேஷ்", "city": "Trichy", "pincode": "620001"},
        "items": [{"name": "TNPSC வழிகாட்டி", "qty": 1, "sku": "BW-TNP-05"}],
        "messages": [
            ("agent",    "வணக்கம் பாலகணேஷ்! TNPSC வழிகாட்டி டெலிவரி மறுக்கப்பட்டது. ஏதாவது பிரச்சனை உள்ளதா?"),
            ("customer", "நான் இந்த புத்தகம் ஆர்டர் செய்யவில்லை. திரும்ப அனுப்புங்கள்."),
            ("agent",    "புரிகிறது! RTO தொடங்கப்பட்டது. எந்த கட்டணமும் வசூலிக்கப்படாது. ✅"),
        ],
        "outcome": "rto",
    },
    {
        "awb": "DEMO-TA-005", "language": "ta", "brand": "SportsFit",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "no_reply",
        "customer": {"name": "வேலுசாமி", "city": "Salem", "pincode": "636001"},
        "items": [{"name": "கிரிக்கெட் பேட்", "qty": 1, "sku": "SF-BAT-08"}],
        "messages": [
            ("agent", "வணக்கம் வேலுசாமி! உங்கள் SportsFit கிரிக்கெட் பேட் டெலிவரி ஆகவில்லை. 48 மணி நேரத்தில் பதில் அளியுங்கள்."),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-TA-006", "language": "ta", "brand": "GadgetPro",
        "reason_code": "ADDRESS_ISSUE", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "சுகந்தி", "city": "Tirunelveli", "pincode": "627001"},
        "items": [{"name": "டேப்லெட் கவர்", "qty": 2, "sku": "GP-TAB-19"}],
        "messages": [
            ("agent",    "வணக்கம் சுகந்தி! டேப்லெட் கவர் ×2 முகவரி பிரச்சனையால் டெலிவரி ஆகவில்லை. முழு முகவரி தரவும்?"),
            ("customer", "அம்மா வீடு 7, கோகுலம் நகர், திருநெல்வேலி 627002."),
            ("agent",    "சரியாக புதுப்பிக்கப்பட்டது! நாளை டெலிவரி நடக்கும். ₹499 தயாராக வைத்திருங்கள். 📱"),
        ],
        "outcome": "address_update",
    },
    {
        "awb": "DEMO-TA-007", "language": "ta", "brand": "KidsJoy",
        "reason_code": "FUTURE_DELIVERY_REQUESTED", "payment_mode": "COD",
        "status": "resolved",
        "customer": {"name": "இளவரசன்", "city": "Vellore", "pincode": "632001"},
        "items": [{"name": "வண்ணம் தீட்டும் செட்", "qty": 1, "sku": "KJ-ART-33"}],
        "messages": [
            ("agent",    "வணக்கம் இளவரசன்! குழந்தைக்கான வண்ணம் தீட்டும் செட் தயாராக உள்ளது. எப்போது டெலிவரி வேண்டும்?"),
            ("customer", "ஞாயிற்றுக்கிழமை மாலை 4 மணிக்கு சரியாக இருக்கும்."),
            ("agent",    "ஞாயிற்றுக்கிழமை மாலை 4-7 மணி டெலிவரி! குழந்தை மகிழ்ச்சியாக இருப்பார் 🎨 ₹599 தயார் வைத்திருங்கள்."),
        ],
        "outcome": "reattempt",
    },
    {
        "awb": "DEMO-TA-008", "language": "ta", "brand": "PharmaPlus",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "no_reply",
        "customer": {"name": "பாண்டியராஜ்", "city": "Puducherry", "pincode": "605001"},
        "items": [{"name": "நீரிழிவு சோதனை கருவி", "qty": 1, "sku": "PP-DIA-11"}],
        "messages": [
            ("agent", "வணக்கம் பாண்டியராஜ்! உங்கள் நீரிழிவு சோதனை கருவி டெலிவரி ஆகவில்லை. உடனடியாக பதில் தரவும் — மருத்துவ அவசியம்."),
        ],
        "outcome": None,
    },
    {
        "awb": "DEMO-TA-009", "language": "ta", "brand": "FoodieBox",
        "reason_code": "COD_NOT_READY", "payment_mode": "COD",
        "status": "opt_out",
        "customer": {"name": "கோமதி", "city": "Erode", "pincode": "638001"},
        "items": [{"name": "வீட்டு தயிர் மேக்கர்", "qty": 1, "sku": "FB-CRD-04"}],
        "messages": [
            ("agent",    "வணக்கம் கோமதி! தயிர் மேக்கர் (₹799) க்கு சரியான நோட்டு இல்லாமல் போனது. ஆன்லைன் பேமெண்ட் வசதியாக இருக்கும்."),
            ("customer", "STOP. எனக்கு இனி தொந்தரவு வேண்டாம்."),
            ("agent",    "சரி. நீங்கள் அனைத்து அறிவிப்புகளிலிருந்தும் நீக்கப்பட்டுள்ளீர்கள். 🙏"),
        ],
        "outcome": "opt_out",
    },
    {
        "awb": "DEMO-TA-010", "language": "ta", "brand": "LuxuryLinen",
        "reason_code": "CUSTOMER_NOT_REACHABLE", "payment_mode": "prepaid",
        "status": "resolved",
        "customer": {"name": "திருமலை", "city": "Thanjavur", "pincode": "613001"},
        "items": [{"name": "பட்டு சேலை", "qty": 1, "sku": "LL-SAR-08"}],
        "messages": [
            ("agent",    "வணக்கம் திருமலை! பட்டு சேலை டெலிவரி ஆகவில்லை. எப்போது வசதியாக இருக்கும்?"),
            ("customer", "நாளை காலை 8 மணிக்கு வாருங்கள்."),
            ("agent",    "நாளை காலை 8-12 மணி டெலிவரி திட்டமிடப்பட்டது. அழகான பட்டு சேலை வரும்! 🥻"),
        ],
        "outcome": "reattempt",
    },
]


# ─────────────────────────────────────────────────────────────────────────────
#  Status mapping
# ─────────────────────────────────────────────────────────────────────────────

STATUS_MAP = {
    "open":      ConversationStatus.OPEN,
    "resolved":  ConversationStatus.RESOLVED,
    "rto":       ConversationStatus.RTO,
    "opt_out":   ConversationStatus.OPT_OUT,
    "escalated": ConversationStatus.ESCALATED,
    "no_reply":  ConversationStatus.NO_REPLY,
}

OPTED_OUT_STATUSES = {ConversationStatus.OPT_OUT}


# ─────────────────────────────────────────────────────────────────────────────
#  Main seeder
# ─────────────────────────────────────────────────────────────────────────────

async def seed():
    # Ensure tables exist
    from app.core.database import Base
    from app.models import db_models  # noqa – registers all models
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Add columns that may be missing from a database created before these
        # columns were introduced. Dialect-aware: PostgreSQL supports
        # ADD COLUMN IF NOT EXISTS with a proper tz type; SQLite has neither,
        # so each statement is attempted and duplicate-column errors swallowed.
        from app.core.database import DB_DIALECT
        _ts_type = "TIMESTAMPTZ" if DB_DIALECT == "postgresql" else "DATETIME"
        _if_not_exists = "IF NOT EXISTS " if DB_DIALECT == "postgresql" else ""
        for col in ("first_message_at", "eligible_after", "reminder_sent_at"):
            col_sql = (
                f"ALTER TABLE outbound_call_queue "
                f"ADD COLUMN {_if_not_exists}{col} {_ts_type}"
            )
            try:
                await conn.exec_driver_sql(col_sql)
            except Exception:
                pass  # column already exists

    async with AsyncSessionLocal() as db:
        # Find existing DEMO AWBs to avoid duplicates
        result = await db.execute(
            select(Conversation.awb).where(Conversation.awb.like("DEMO-%"))
        )
        existing_awbs = {r[0] for r in result.all()}

        created = 0
        skipped = 0

        for spec in CONVERSATIONS:
            awb = spec["awb"]
            if awb in existing_awbs:
                skipped += 1
                continue

            conv_id   = uuid.uuid4().hex
            status    = STATUS_MAP[spec["status"]]
            opted_out = status in OPTED_OUT_STATUSES
            escalated = spec["status"] == "escalated"

            # Timestamps spread over past 36 hours
            base_time = _now(offset_hours=36 - created * 0.6)

            conv = Conversation(
                id=conv_id,
                awb=awb,
                brand=spec["brand"],
                reason_code=spec["reason_code"],
                language=spec["language"],
                status=status,
                opted_out=opted_out,
                escalated=escalated,
                ndr_snapshot={
                    "awb": awb,
                    "brand": spec["brand"],
                    "reason_code": spec["reason_code"],
                    "payment_mode": spec["payment_mode"],
                    "customer": {
                        "name": spec["customer"]["name"],
                        "preferred_language": spec["language"],
                    },
                    "address": {
                        "city": spec["customer"]["city"],
                        "pincode": spec["customer"]["pincode"],
                        "line1": "Demo address line",
                    },
                    "items": spec["items"],
                    "attempt_no": 1,
                    "courier_remark": "Could not deliver",
                    "_demo": True,
                },
                estimated_cost_usd=round(0.0002 + len(spec["messages"]) * 0.00005, 6),
            )
            db.add(conv)

            # Messages
            for i, (role, text) in enumerate(spec["messages"]):
                msg_time = base_time + datetime.timedelta(minutes=i * 3)
                db.add(Message(
                    conversation_id=conv_id,
                    role=role,
                    text=text,
                    created_at=msg_time,
                ))

            # Action record for resolved/rto/prepaid outcomes
            outcome = spec.get("outcome")
            if outcome and outcome not in ("opt_out", "escalated", None):
                action_map = {
                    "reattempt":      "reattempt",
                    "address_update": "address_update",
                    "prepaid":        "prepaid",
                    "rto":            "rto",
                }
                action_type = action_map.get(outcome)
                if action_type:
                    db.add(ActionRecord(
                        conversation_id=conv_id,
                        action_type=action_type,
                        status=ActionStatus.SUCCESS,
                        payload={"awb": awb, "demo": True},
                        tms_response={"status": "ok", "demo": True},
                    ))

            # Outbound queue entry for no_reply conversations
            if spec["status"] == "no_reply":
                fma = base_time
                db.add(OutboundCallQueue(
                    conversation_id=conv_id,
                    awb=awb,
                    language=spec["language"],
                    status=OutboundCallStatus.PENDING,
                    first_message_at=fma,
                    eligible_after=fma + datetime.timedelta(hours=12),
                ))

            created += 1

        # ── Demo brand configurations (idempotent by brand_name) ──────────
        from app.models.db_models import BrandConfig
        existing_brands = {
            r[0] for r in (await db.execute(select(BrandConfig.brand_name))).all()
        }
        demo_brands = [
            ("FashionHub",  "Style Assistant",  "friendly",     "en, hinglish",
             "reattempt, address_update, prepaid", "rto, opt_out",
             "Hi! I'm here to help reschedule your FashionHub delivery. 🧵"),
            ("TechZone",   "Tech Support Bot", "professional", "en, hi",
             "reattempt, address_update, prepaid", "rto",
             "Hello! TechZone delivery support here. How can I help with your order? 🔧"),
            ("HomeCraft",  "Home Helper",     "friendly",     "en, hinglish, hi",
             "reattempt, address_update, prepaid", "opt_out",
             "Namaste! HomeCraft delivery assistance at your service. 🏺"),
            ("PharmaPlus", "MediCare Agent",  "professional", "en, hi, ta",
             "reattempt, address_update, prepaid, escalate", "rto",
             "Hello! This is PharmaPlus priority delivery support. 🩺"),
        ]
        brands_added = 0
        for name, agent_name, tone, langs, allowed, restricted, greeting in demo_brands:
            if name in existing_brands:
                continue
            db.add(BrandConfig(
                brand_name=name,
                agent_name=agent_name,
                tone=tone,
                allowed_languages=langs,
                allowed_actions=allowed,
                restricted_actions=restricted,
                greeting=greeting,
                active=True,
            ))
            brands_added += 1

        await db.commit()

        # ── One-time sanitize of existing brand rows (no deletions) ────────
        # 1) tones outside the schema's allowed set → 'empathetic'
        # 2) comma-string action columns → proper JSON lists
        all_brands = (await db.execute(select(BrandConfig))).scalars().all()
        _VALID = {"professional", "empathetic", "formal", "friendly"}
        def _to_list(v):
            if v is None: return None
            if isinstance(v, str):
                items = [s.strip() for s in v.split(",") if s.strip()]
                return items or None
            if isinstance(v, (list, tuple)):
                items = [str(s).strip() for s in v if str(s).strip()]
                return items or None
            return None
        fixed = 0
        for b in all_brands:
            changed = False
            if (b.tone or "").lower() not in _VALID:
                b.tone = "empathetic"; changed = True
            new_allowed = _to_list(b.allowed_actions)
            if new_allowed != b.allowed_actions:
                b.allowed_actions = new_allowed; changed = True
            new_restricted = _to_list(b.restricted_actions)
            if new_restricted != b.restricted_actions:
                b.restricted_actions = new_restricted; changed = True
            if isinstance(b.allowed_languages, (list, tuple)):
                b.allowed_languages = ",".join(b.allowed_languages); changed = True
            if changed: fixed += 1
        if fixed:
            await db.commit()

        return created, skipped, brands_added


if __name__ == "__main__":
    created, skipped, brands_added = asyncio.run(seed())
    total = len(CONVERSATIONS)
    print(f"✅ Seeded {created} new demo conversations ({skipped} already existed, {total} total defined).")
    print(f"🏷️  Seeded {brands_added} new demo brand configurations.")
    by_lang: dict[str, int] = {}
    for spec in CONVERSATIONS:
        lang = spec["language"]
        by_lang[lang] = by_lang.get(lang, 0) + 1
    for lang, count in sorted(by_lang.items()):
        print(f"   {lang:12s}: {count}")
