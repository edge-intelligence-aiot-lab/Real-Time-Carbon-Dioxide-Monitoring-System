"""Persist exact selected database readings, independent of Vercel filesystem."""
import json
import uuid
from mysql.connector import IntegrityError
from contextlib import closing
from datetime import datetime, timezone
from flask import jsonify, request, render_template


def install_saved_routes(app, connect, columns, format_reading):
    @app.get('/saved-readings')
    def saved_readings_page():
        return render_template('saved.html')

    @app.route('/api/saved-readings', methods=['GET','POST'])
    def saved_readings_api():
        if request.method == 'GET':
            try:
                before = int(request.args.get('before', '0'))
                if not 0 <= before <= 18446744073709551615: raise ValueError()
            except ValueError:
                return jsonify(error='Invalid page.'), 400
            with closing(connect()) as connection, closing(connection.cursor(dictionary=True)) as cursor:
                if before:
                    cursor.execute('SELECT id, reading_id, label, note, snapshot_json, saved_at FROM saved_readings WHERE id < %s ORDER BY id DESC LIMIT 51', (before,))
                else:
                    cursor.execute('SELECT id, reading_id, label, note, snapshot_json, saved_at FROM saved_readings ORDER BY id DESC LIMIT 51')
                rows = cursor.fetchall()
            page = rows[:50]
            return jsonify(items=[dict(id=r['id'], reading_id=r['reading_id'], label=r['label'], note=r['note'], reading=json.loads(r['snapshot_json']), saved_at=r['saved_at'].replace(tzinfo=timezone.utc).isoformat()) for r in page], next_before=page[-1]['id'] if len(rows)>50 else None)
        data = request.get_json(silent=True)
        if not isinstance(data,dict): return jsonify(error='Send a reading to save.'),400
        rid, key = data.get('reading_id'), data.get('request_id')
        label, note = data.get('label',''), data.get('note','')
        if type(rid) is not int or rid <= 0 or not isinstance(label,str) or not isinstance(note,str) or len(label)>120 or len(note)>1000:
            return jsonify(error='Invalid reading, trial name, or note.'),400
        try:
            if str(uuid.UUID(key)) != key: raise ValueError()
        except (ValueError,TypeError,AttributeError):
            return jsonify(error='Invalid save identifier.'),400
        with closing(connect()) as connection, closing(connection.cursor(dictionary=True)) as cursor:
            cursor.execute('SELECT id FROM saved_readings WHERE request_id=%s',(key,))
            existing=cursor.fetchone()
            if existing: return jsonify(id=existing['id'],status='saved'),200
            cursor.execute(f'SELECT id, {columns}, recorded_at FROM readings WHERE id=%s',(rid,))
            row=cursor.fetchone()
            if not row: return jsonify(error='That reading is no longer available.'),404
            snapshot=format_reading(row)
            now=datetime.now(timezone.utc).replace(tzinfo=None,microsecond=0)
            try:
                cursor.execute('INSERT INTO saved_readings (request_id, reading_id, label, note, snapshot_json, saved_at) VALUES (%s,%s,%s,%s,%s,%s)',(key,rid,label.strip(),note.strip(),json.dumps(snapshot,allow_nan=False),now))
            except IntegrityError as error:
                if error.errno != 1062:
                    raise
                # Another request may have committed the same key after our first
                # SELECT. Start a new transaction so its committed row is visible.
                # SELECT + INSERT permissions suffice; no UPDATE grant is needed.
                connection.rollback()
                cursor.execute('SELECT id FROM saved_readings WHERE request_id=%s',(key,))
                existing = cursor.fetchone()
                if existing:
                    return jsonify(id=existing['id'],status='saved'),200
                raise
            saved_id=cursor.lastrowid
            connection.commit()
        return jsonify(id=saved_id,status='saved'),201
