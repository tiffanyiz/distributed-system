#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import csv
import json
import time
from datetime import datetime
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
qos = int(os.environ.get('MQTT_QOS', 1))

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mqtt_sub_log.csv')
CSV_HEADER = [
    'timestamp_iso', 'node_id', 'protocol', 't_send_ms', 
    't_recv_ms', 'payload_bytes', 'suhu', 'sequence_no'
]

if not os.path.exists(LOG_FILE):
    with open(LOG_FILE, mode='w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(CSV_HEADER)

if not username or not password:
    print('Error: Set MQTT_USERNAME dan MQTT_PASSWORD di file .env')
    sys.exit(1)

def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        print(f'Berhasil terhubung ke broker MQTT {broker}:{port}')
        client.subscribe(topic, qos=qos)
        print(f'Berlangganan topik: {topic} (QoS: {qos})')
    else:
        print(f'Gagal terhubung ke broker, error code: {rc}')
        sys.exit(1)

def on_message(client, userdata, message, properties=None):
    t_recv_ms = int(time.time() * 1000)
    timestamp_iso = datetime.utcnow().isoformat() + 'Z'
    payload_bytes = len(message.payload)
    
    try:
        data = json.loads(message.payload.decode('utf-8'))
        node_id = data.get('node_id', 'unknown')
        suhu = float(data.get('suhu', 0.0))
        sequence_no = int(data.get('sequence_no', 0))
        t_send_ms = int(data.get('t_send_ms', 0))
        
        with open(LOG_FILE, mode='a', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow([
                timestamp_iso, node_id, 'mqtt', t_send_ms,
                t_recv_ms, payload_bytes, suhu, sequence_no
            ])
            
        latency = t_recv_ms - t_send_ms
        print(f'[MQTT SUB] Node: {node_id} | Seq: {sequence_no} | Suhu: {suhu} C | Latency: {latency} ms | Bytes: {payload_bytes}')
    except Exception as e:
        print(f'[MQTT SUB ERROR] Gagal parse payload: {e}')

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.username_pw_set(username, password)
client.tls_set()
client.on_connect = on_connect
client.on_message = on_message

try:
    print(f'Menghubungkan ke broker {broker}...')
    client.connect(broker, port, keepalive=60)
except Exception as e:
    print(f'Gagal menghubungkan: {e}')
    sys.exit(1)

try:
    print('Menunggu pesan... (Tekan Ctrl+C untuk keluar)')
    client.loop_forever()
except KeyboardInterrupt:
    print('\nSubscriber dihentikan.')
    client.disconnect()
