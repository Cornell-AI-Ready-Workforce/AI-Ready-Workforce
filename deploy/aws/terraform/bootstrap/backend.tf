# Deliberately no backend block on first checkout: this root must create the S3
# bucket and KMS key before it can use them. After the initial local-state
# apply, copy backend.s3.tf.example to the ignored backend.s3.tf and migrate the
# state using the workflow in README.md.
