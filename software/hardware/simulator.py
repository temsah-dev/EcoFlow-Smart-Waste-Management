import requests
import random
import time


BASE_URL = "http://127.0.0.1:8000/api"

DEVICE_ID = "ecoflow-bin-01"
PHONE_NUMBER = "01000000001"


while True:

    # 1. Identify student
    identify_data = {
        "device_id": DEVICE_ID,
        "phone_number": PHONE_NUMBER,
    }

    response = requests.post(
        f"{BASE_URL}/hardware/identify-user/",
        json=identify_data
    )

    print("Identify User:", response.json())

    if response.status_code != 200:
        print("User is not authorized.")
        time.sleep(10)
        continue

    data = response.json()

    session_id = data["session_id"]

    # 2. AI classification simulation
    material = random.choice([
        "plastic",
        "paper",
        "metal",
        "unknown"
    ])

    confidence = round(random.uniform(0.80, 0.99), 2)

    waste_data = {
        "device_id": DEVICE_ID,
        "session_id": session_id,
        "material": material,
        "confidence": confidence,
    }

    response = requests.post(
        f"{BASE_URL}/hardware/waste/",
        json=waste_data
    )

    print("Waste:", response.json())

    # 3. Sensors simulation
    sensor_data = {
        "device_id": DEVICE_ID,
        "plastic_fill": random.randint(0, 100),
        "paper_fill": random.randint(0, 100),
        "metal_fill": random.randint(0, 100),
    }

    response = requests.post(
        f"{BASE_URL}/hardware/sensors/",
        json=sensor_data
    )

    print("Sensors:", response.json())

    print("-" * 50)

    time.sleep(10)