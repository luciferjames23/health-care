"""
manage_flows.py — create / update / publish the patient-registration WhatsApp Flows.

Run manually (never at app startup), from backend/:

    python whatsapp_flows/manage_flows.py generate
        Writes whatsapp_flows/generated/registration_<code>.json for every language.

    python whatsapp_flows/manage_flows.py deploy [--lang EN TA ...] [--publish]
        For each language: finds the flow "patient_registration_<code>" on the WhatsApp
        Business Account (creates it if missing), uploads the generated Flow JSON and
        prints Meta's validation result. Without --publish the flow stays in DRAFT
        (send it with WHATSAPP_FLOW_MODE=draft, e.g. to the Meta test number).
        With --publish it is published (irreversible for that version; edits then need
        a new flow). Prints the env lines to add to backend/.env.

    python whatsapp_flows/manage_flows.py status
        Lists the registration flows with their id and status.

Requires in backend/.env: META_WHATSAPP_ACCESS_TOKEN (whatsapp_business_management scope),
META_WHATSAPP_BUSINESS_ACCOUNT_ID, META_GRAPH_API_VERSION.

After deploying, set in backend/.env and restart the backend:
    REGISTRATION_MODE=flow                 # 'chat' keeps the conversational registration
    WHATSAPP_FLOW_MODE=draft|published     # draft only while testing
    WHATSAPP_FLOW_ID_REGISTRATION_EN=...   # one per language (printed by deploy)
    WHATSAPP_FLOW_TOKEN_TTL_MINUTES=1440   # optional, how long a sent form stays valid
"""
import argparse
import json
import os
import ssl
import sys

import requests
from requests.adapters import HTTPAdapter

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

import db_config  # noqa: E402  (loads backend/.env)
from whatsapp_flows.registration_flow import LANGUAGE_CODES, build_registration_flow, flow_name  # noqa: E402

GENERATED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "generated")
CODE_TO_LANGUAGE = {code: lang for lang, code in LANGUAGE_CODES.items()}


class _SystemTrustAdapter(HTTPAdapter):
    """Verifies TLS against the OS certificate store (works behind TLS-inspecting antivirus/proxies)."""
    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = ssl.create_default_context()
        return super().init_poolmanager(*args, **kwargs)


HTTP = requests.Session()
HTTP.mount("https://", _SystemTrustAdapter())


def _graph():
    token = os.getenv("META_WHATSAPP_ACCESS_TOKEN") or os.getenv("WHATSAPP_ACCESS_TOKEN")
    waba = os.getenv("META_WHATSAPP_BUSINESS_ACCOUNT_ID")
    version = os.getenv("META_GRAPH_API_VERSION", "v25.0")
    if not token or not waba:
        sys.exit("META_WHATSAPP_ACCESS_TOKEN and META_WHATSAPP_BUSINESS_ACCOUNT_ID must be set in backend/.env")
    return f"https://graph.facebook.com/{version}", waba, {"Authorization": f"Bearer {token}"}


def _check(res: requests.Response, action: str) -> dict:
    try:
        body = res.json()
    except ValueError:
        body = {"raw": res.text}
    if not res.ok:
        sys.exit(f"{action} failed (HTTP {res.status_code}): {json.dumps(body, ensure_ascii=False)}")
    return body


def generated_path(language: str) -> str:
    return os.path.join(GENERATED_DIR, f"registration_{LANGUAGE_CODES[language].lower()}.json")


def cmd_generate(_args) -> None:
    os.makedirs(GENERATED_DIR, exist_ok=True)
    for language in LANGUAGE_CODES:
        path = generated_path(language)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(build_registration_flow(language), f, ensure_ascii=False, indent=2)
            f.write("\n")
        print(f"wrote {os.path.relpath(path, BACKEND_DIR)}")


def _existing_flows(base, waba, headers) -> dict:
    flows, url = {}, f"{base}/{waba}/flows?fields=id,name,status&limit=100"
    while url:
        body = _check(HTTP.get(url, headers=headers, timeout=20), "List flows")
        for f in body.get("data", []):
            flows[f["name"]] = f
        url = body.get("paging", {}).get("next")
    return flows


def cmd_status(_args) -> None:
    base, waba, headers = _graph()
    flows = _existing_flows(base, waba, headers)
    for language, code in LANGUAGE_CODES.items():
        f = flows.get(flow_name(language))
        print(f"{code}: {f['id'] + '  ' + f['status'] if f else 'not created'}")


def cmd_deploy(args) -> None:
    base, waba, headers = _graph()
    codes = [c.upper() for c in (args.lang or list(CODE_TO_LANGUAGE))]
    unknown = [c for c in codes if c not in CODE_TO_LANGUAGE]
    if unknown:
        sys.exit(f"Unknown language code(s): {unknown}. Use: {sorted(CODE_TO_LANGUAGE)}")

    cmd_generate(args)
    flows = _existing_flows(base, waba, headers)
    env_lines = []
    for code in codes:
        language = CODE_TO_LANGUAGE[code]
        name = flow_name(language)
        existing = flows.get(name)
        if existing and existing.get("status") == "PUBLISHED":
            print(f"{code}: {name} is already PUBLISHED ({existing['id']}); published flows cannot be edited. "
                  f"Deprecate it in WhatsApp Manager to replace it.")
            env_lines.append(f"WHATSAPP_FLOW_ID_REGISTRATION_{code}={existing['id']}")
            continue
        if existing:
            flow_id = existing["id"]
        else:
            body = _check(HTTP.post(f"{base}/{waba}/flows", headers=headers,
                                        data={"name": name, "categories": json.dumps(["SIGN_UP"])}, timeout=20),
                          f"Create flow {name}")
            flow_id = body["id"]
            print(f"{code}: created {name} ({flow_id})")

        with open(generated_path(language), "rb") as f:
            body = _check(HTTP.post(f"{base}/{flow_id}/assets", headers=headers,
                                        data={"name": "flow.json", "asset_type": "FLOW_JSON"},
                                        files={"file": ("flow.json", f, "application/json")}, timeout=30),
                          f"Upload Flow JSON for {name}")
        errors = body.get("validation_errors") or []
        if errors:
            print(f"{code}: Meta validation errors:\n{json.dumps(errors, ensure_ascii=False, indent=2)}")
            continue
        print(f"{code}: Flow JSON uploaded, no validation errors")

        if args.publish:
            _check(HTTP.post(f"{base}/{flow_id}/publish", headers=headers, timeout=20), f"Publish {name}")
            print(f"{code}: published")
        env_lines.append(f"WHATSAPP_FLOW_ID_REGISTRATION_{code}={flow_id}")

    if env_lines:
        print("\nAdd to backend/.env:")
        print(f"REGISTRATION_MODE=flow\nWHATSAPP_FLOW_MODE={'published' if args.publish else 'draft'}")
        print("\n".join(env_lines))


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the patient registration WhatsApp Flows")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("generate", help="Write the per-language Flow JSON files").set_defaults(func=cmd_generate)
    sub.add_parser("status", help="List registration flows on the WABA").set_defaults(func=cmd_status)
    deploy = sub.add_parser("deploy", help="Create/update (and optionally publish) the flows")
    deploy.add_argument("--lang", nargs="*", help="Language codes (default: all)")
    deploy.add_argument("--publish", action="store_true", help="Publish after a clean upload")
    deploy.set_defaults(func=cmd_deploy)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
