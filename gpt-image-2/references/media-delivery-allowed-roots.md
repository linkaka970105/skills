# Hermes media delivery allowed roots

1. Verify that the exact output file opens or passes a format check such as `file "$SRC"`. Resolve its absolute path and confirm it is inside a media root allowed by the active Hermes runtime. A valid image in an arbitrary workspace folder may be omitted even when the text message sends successfully.
2. If the file is outside the allowlist, copy it under a verified allowed cache. Use the active profile's `image_cache` if allowed, not a path copied from another machine. Keep the source intact.

   ```bash
   SRC=/absolute/path/to/generated-image.png
   DST_DIR="${HERMES_HOME:-$HOME/.hermes}/image_cache"
   mkdir -p "$DST_DIR"
   DELIVERY_DIR=$(mktemp -d "$DST_DIR/image-XXXXXXXX")
   DST="$DELIVERY_DIR/$(basename "$SRC")"
   cp "$SRC" "$DST"
   file "$DST"
   ```

3. Send `MEDIA:` followed by the exact absolute cached path where the platform supports it. If the user reports only receiving text, do not repeat the rejected path. For Feishu, send a native image to the current chat and verify the returned message type. Do not count a text receipt or plain URL as successful attachment delivery.
