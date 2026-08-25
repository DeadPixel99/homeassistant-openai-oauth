# OpenAI OAuth Conversation for Home Assistant

Unofficial Home Assistant custom integration that uses ChatGPT/Codex OAuth tokens against the ChatGPT Codex Responses backend, instead of the public OpenAI API key endpoint.

## Features

- Conversation agent for Home Assistant Assist
- Home Assistant Assist LLM tool/control support
- `generate_content` service
- `generate_image` service using GPT Image 2 through the Responses
  image-generation tool
- `analyze_image` service for camera/image entities, image URLs, and local image files
- Automatic OAuth token refresh
- Live model discovery from the Codex backend during setup and reconfiguration
- Model selection can be changed later from the integration's **Reconfigure** flow
- Manual OAuth callback flow compatible with Home Assistant running on a server while the browser is on another device

## Important warnings

This is unofficial and experimental.

- This does **not** use the public OpenAI `/v1` API key endpoint.
- ChatGPT/Codex OAuth and `https://chatgpt.com/backend-api/codex/responses` are not a stable public Home Assistant integration surface.
- OpenAI may change or block this flow at any time.
- Use at your own risk and review OpenAI/Home Assistant terms before relying on it.
- Do not commit Home Assistant `.storage` files or copied OAuth tokens.

## Installation with HACS custom repository

1. In HACS, add this repository as a custom repository of type **Integration**.
2. Install **OpenAI OAuth Conversation**.
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration**.
5. Search for **OpenAI OAuth Conversation**.
6. Follow the sign-in flow:
   - open the generated OpenAI login URL
   - complete login
   - when your browser lands on `localhost:1455` and shows a connection error, copy the full URL from the address bar
   - paste that full callback URL into Home Assistant
   - select one of the models currently available to your OpenAI account

To switch an existing integration to a newer model, open its menu under
**Settings → Devices & services**, choose **Reconfigure**, and select a model from
the freshly fetched Codex model catalog.

## Manual installation

Copy:

```text
custom_components/openai_oauth_conversation
```

to:

```text
/config/custom_components/openai_oauth_conversation
```

Then restart Home Assistant.

## Services

### `openai_oauth_conversation.generate_content`

Generate text from a prompt.

### `openai_oauth_conversation.analyze_image`

Analyze one or more images via:

- `entity_id`: camera/image entity
- `image_file`: local path, e.g. `/config/www/snapshot.jpg`
- `image_url`: remote URL

Example action data:

```yaml
config_entry: YOUR_CONFIG_ENTRY_ID
prompt: Describe what is visible in this image.
entity_id:
  - camera.front_door
```

### `openai_oauth_conversation.generate_image`

Generate a PNG through the Responses API image-generation tool and save it in
Home Assistant's local media directory.

Example action data:

```yaml
config_entry: YOUR_CONFIG_ENTRY_ID
prompt: A cozy modern living room at sunset, photorealistic, no text.
filename: living-room.png
```

The optional `model` field selects the mainline model that invokes the image
generation tool. If omitted, the integration's configured model is used. The
service response contains the saved path and a `media-source://` content ID.

## Security notes

This repository should contain only source code and static assets.

Never include:

- `/config/.storage/core.config_entries`
- OAuth access tokens
- OAuth refresh tokens
- Home Assistant long-lived access tokens
- private URLs, IPs, automations, camera snapshots, or personal config

## Support St. Jude Children’s Research Hospital

I’m raising funds for St. Jude to help support its mission: advancing cures and prevention for pediatric catastrophic diseases while ensuring families never receive a bill from St. Jude for treatment, travel, housing, or food.

[Donate to my St. Jude fundraiser](https://fundraising.stjude.org/site/TR?px=9314303&fr_id=162728&pg=personal)
