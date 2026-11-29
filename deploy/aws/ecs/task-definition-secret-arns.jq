.containerDefinitions[]?
| (
    .secrets[]?.valueFrom,
    (
      .environment[]?
      | select(.name == "AIW_JWT_SIGNING_KEYS_SECRET_ID")
      | .value
    )
  )
