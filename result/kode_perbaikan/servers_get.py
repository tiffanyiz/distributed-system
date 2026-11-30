# Tambahkan potongan ini ke REST/servers.py (sebelum if __name__ == "__main__") untuk Blok E.
# Server menyimpan data terakhir tiap node; konsumen (dashboard) polling GET /latest.
LAST = {}

@app.route("/latest", methods=["GET"])
def latest():
    return jsonify(list(LAST.values()))

# Di receive_temperature(), setelah validasi dan sebelum return, tambahkan:
#     LAST[node_id] = {"node_id": node_id, "suhu": suhu, "sequence_no": sequence_no, "t_send": t_send_ms}
# Juga ubah app.run(host="127.0.0.1") menjadi host="0.0.0.0" agar bisa diakses laptop lain.
