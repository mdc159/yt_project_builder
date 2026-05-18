# The video at 10:32 shows a screenshot of a Python script for parsing a dataset.
# The following is a transcription of the visible code.

import tensorflow as tf

raw_dataset = tf.data.TFRecordDataset(f"records/{RECORDS_DIR}/tfrecords-00000-of-....")

feature_description = {
    'feature_description': tf.io.FixedLenFeature([], tf.string, default_value=''),
    'mac': tf.io.FixedLenFeature([], tf.string, default_value=''),
    'pos': tf.io.FixedLenFeature([], tf.string, default_value=''),
    'time': tf.io.FixedLenFeature([], tf.int64, default_value=0),
    'rssi': tf.io.FixedLenFeature([], tf.int64, default_value=0),
    'css': tf.io.FixedLenFeature([], tf.string, default_value='')
}

def _parse_function(proto_feature_description):
    record = tf.io.parse_single_example(proto, feature_description)

    # Channel coefficients for all antennas over all subcarriers. complex-valued
    record['css'] = tf.ensure_shape(tf.io.parse_tensor(record['css'], out_type = tf.complex64), (4, 2, 64))

    # MAC address of transmitter
    record['mac'] = tf.ensure_shape(tf.io.parse_tensor(record['mac'], out_type = tf.uint8), (6))

    # Position of the satellite determined by a tachymeter pointed at a prism mounted on top of the sensor. In meters (x,y,z coordinates)
    record['pos'] = tf.ensure_shape(tf.io.parse_tensor(record['pos'], out_type = tf.float64), (3))

    # Received signal strength indicator (in dBm) for all antennas
    record['rssi'] = tf.ensure_shape(tf.io.parse_tensor(record['rssi'], out_type = tf.float32), (4, 2, 2))

    # Timestamp of measurement. Second since UNIX epoch.
    record['time'] = tf.ensure_shape(tf.io.parse_tensor(record['time'], out_type = tf.float64), (1))

    return record

dataset = raw_dataset.map(_parse_function, num_parallel_calls = tf.data.experimental.AUTOTUNE)

# Optional: cache dataset in RAM for faster training
dataset = dataset.cache()