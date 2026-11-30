import os
import sys
import time
import json
import random
import paho.mqtt.client as mqtt

def load_dotenv(path=None):
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, _, value = line.partition('=')
                os.environ.setdefault(key.strip(), value.strip())

load_dotenv()

broker = os.environ.get('MQTT_BROKER', 'capybara.lmq.cloudamqp.com')
port = int(os.environ.get('MQTT_PORT', 8883))
username = os.environ.get('MQTT_USERNAME')
password = os.environ.get('MQTT_PASSWORD')
topic = os.environ.get('MQTT_TOPIC', 'sister/temp')
node_id = os.environ.get('NODE_ID', 'node_laptop_1')
qos = int(os.environ.get('MQTT_QOS', 1))

if not username or not password:
    print('Error: Set MQTT_USERNAME dan MQTT_PASSWORD di file .env')
    sys.exit(1)

def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        print(f'Berhasil terhubung ke broker MQTT {broker}:{port}')
    else:
        print(f'Gagal terhubung ke broker, error code: {rc}')
        sys.exit(1)

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.username_pw_set(username, password)
client.tls_set()
client.on_connect = on_connect

try:
    print(f'Menghubungkan ke broker {broker}...')
    client.connect(broker, port, keepalive=60)
    client.loop_start()
except Exception as e:
    print(f'Koneksi gagal: {e}')
    sys.exit(1)

sequence_no = 1
print(f'Memulai publisher MQTT (Node: {node_id}, Topic: {topic}, QoS: {qos})...')

try:
    while True:
        t_send_ms = int(time.time() * 1000)
        suhu = round(random.uniform(24.0, 32.0), 2)
        payload_dict = {
            'node_id': node_id,
            'suhu': suhu,
            'sequence_no': sequence_no,
            't_send_ms': t_send_ms
        }
        payload_str = json.dumps(payload_dict)
        client.publish(topic, payload_str, qos=qos)
        print(f'[MQTT PUB] Seq: {sequence_no} | Suhu: {suhu} C | Bytes: {len(payload_str.encode("utf-8"))} | QoS: {qos}')
        sequence_no += 1
        time.sleep(1)
except KeyboardInterrupt:
    print('\nPublisher dihentikan.')
    client.loop_stop()
    client.disconnect()
