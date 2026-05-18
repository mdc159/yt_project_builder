# Transcribed (and bug-fixed) from the ESPARGOS video at ~10:32.
# Original transcription had: undefined RECORDS_DIR, a truncated filename
# pattern (".... "), a bad parameter name (`proto_feature_description` vs
# `proto`), and `time`/`rssi` declared as int64 while the parser called
# parse_tensor on them. Fixed below.

import glob
import os
import sys

import tensorflow as tf

# Point this at a directory of ESPARGOS tfrecord shards, e.g.
#   export RECORDS_DIR=/path/to/espargos/run01
RECORDS_DIR = os.environ.get("RECORDS_DIR")
if not RECORDS_DIR:
    print("Set RECORDS_DIR to a directory containing tfrecord shards.", file=sys.stderr)
    sys.exit(1)

pattern = os.path.join("records", RECORDS_DIR, "tfrecords-*-of-*")
files = sorted(glob.glob(pattern))
if not files:
    print(f"No tfrecord shards matched {pattern}", file=sys.stderr)
    sys.exit(1)

raw_dataset = tf.data.TFRecordDataset(files)

# All fields are stored as serialized tensors (bytes), then decoded with
# parse_tensor below to recover their real dtype and shape.
feature_description = {
    'mac':  tf.io.FixedLenFeature([], tf.string, default_value=''),
    'pos':  tf.io.FixedLenFeature([], tf.string, default_value=''),
    'time': tf.io.FixedLenFeature([], tf.string, default_value=''),
    'rssi': tf.io.FixedLenFeature([], tf.string, default_value=''),
    'css':  tf.io.FixedLenFeature([], tf.string, default_value=''),
}

def _parse_function(proto):
    record = tf.io.parse_single_example(proto, feature_description)

    # Channel coefficients for all antennas over all subcarriers (complex-valued)
    record['css'] = tf.ensure_shape(tf.io.parse_tensor(record['css'], out_type=tf.complex64), (4, 2, 64))

    # MAC address of transmitter
    record['mac'] = tf.ensure_shape(tf.io.parse_tensor(record['mac'], out_type=tf.uint8), (6,))

    # Position from tachymeter pointed at a prism on top of the sensor, meters (x, y, z)
    record['pos'] = tf.ensure_shape(tf.io.parse_tensor(record['pos'], out_type=tf.float64), (3,))

    # Received signal strength indicator (dBm) for all antennas
    record['rssi'] = tf.ensure_shape(tf.io.parse_tensor(record['rssi'], out_type=tf.float32), (4, 2, 2))

    # Timestamp of measurement. Seconds since UNIX epoch.
    record['time'] = tf.ensure_shape(tf.io.parse_tensor(record['time'], out_type=tf.float64), (1,))

    return record

dataset = raw_dataset.map(_parse_function, num_parallel_calls=tf.data.experimental.AUTOTUNE)

# Optional: cache dataset in RAM for faster training
dataset = dataset.cache()

# Smoke-print the first record so you can confirm shapes/dtypes.
for record in dataset.take(1):
    for k, v in record.items():
        print(f"{k}: shape={tuple(v.shape)} dtype={v.dtype.name}")
