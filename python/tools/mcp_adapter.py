# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Fineract REST client used by the MCP domain tools.

Thin requests-based adapter over the Apache Fineract backend: tenant + auth
headers, connect/read timeouts, TLS switch and readable error parsing. Domain
tools never talk to Fineract directly — they go through this adapter so the
HTTP contract stays in one place.
"""

import io
import logging
import math
import os
import threading
from typing import Any, Optional, Union
from urllib.parse import urlsplit

import requests
from dotenv import load_dotenv

# 1. Set up enterprise-grade logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - [MCP Adapter] %(message)s')
logger = logging.getLogger(__name__)

# Load variables from the .env file
load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

# Defaults for MIFOSX_CONNECT_TIMEOUT_SECONDS and MIFOSX_READ_TIMEOUT_SECONDS.
# requests has no timeout of its own: without one it waits forever, so a
# backend that accepts the connection and then goes quiet would block the
# calling agent's tool call with nothing to interrupt it.
DEFAULT_CONNECT_TIMEOUT = 10.0
DEFAULT_READ_TIMEOUT = 60.0


class FineractAdapter:
    """HTTP client for the Fineract REST API used by the MCP domain tools.

    Owns the tenant/auth headers, the request timeouts and the TLS switch;
    every executor (JSON GET/POST, multipart) lives behind its own method.
    """

    def __init__(self):
        """Configure the Fineract endpoint, credentials and timeouts."""
        self.base_url = (os.getenv("MIFOSX_BASE_URL") or "").strip().rstrip("/")
        self.tenant_id = os.getenv("MIFOSX_TENANT_ID", "default")
        self.username = os.getenv("MIFOSX_USERNAME")
        self.password = os.getenv("MIFOSX_PASSWORD")
        self.timeout = (
            self._timeout_seconds("MIFOSX_CONNECT_TIMEOUT_SECONDS", DEFAULT_CONNECT_TIMEOUT),
            self._timeout_seconds("MIFOSX_READ_TIMEOUT_SECONDS", DEFAULT_READ_TIMEOUT),
        )
        self._thread_local = threading.local()

        # Default to False (secure) - SSL verification enabled by default
        # Set MIFOSX_SKIP_TLS_VERIFY=true only for local dev with self-signed certs
        self.verify_ssl = os.getenv("MIFOSX_SKIP_TLS_VERIFY", "false").lower() != "true"

        # Only suppress SSL warnings if verification is disabled
        if not self.verify_ssl:
            requests.packages.urllib3.disable_warnings(
                requests.packages.urllib3.exceptions.InsecureRequestWarning
            )

    def _get_session(self) -> requests.Session:
        """Return a thread-local ``requests.Session`` for connection reuse."""
        session = getattr(self._thread_local, "session", None)
        if session is None:
            session = requests.Session()
            self._thread_local.session = session
        return session

    def _build_url(self, endpoint: str) -> str:
        """Validate ``self.base_url`` and join it with ``endpoint``."""
        base = (self.base_url or "").strip().rstrip("/")
        if not base:
            raise ValueError("MIFOSX_BASE_URL is not configured")
        parsed = urlsplit(base)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"MIFOSX_BASE_URL must be an http or https URL, got {base!r}")
        clean_endpoint = endpoint.lstrip("/")
        return f"{base}/{clean_endpoint}" if clean_endpoint else base

    @staticmethod
    def _timeout_seconds(name: str, default: float) -> float:
        """Read a positive finite timeout (seconds) from the environment."""
        value = float(os.getenv(name, str(default)))
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a finite positive number")
        return value

    def _get_headers(self):
        """Builds the mandatory headers for Fineract."""
        return {
            "Fineract-Platform-TenantId": self.tenant_id,
            "Content-Type": "application/json"
        }

    def _parse_fineract_error(self, response: requests.Response) -> str:
        """Extracts readable error messages from Fineract's complex JSON error responses.

        Fineract sends a generic `developerMessage` ("validation errors which
        are provided") *and* a specific `errors[]` list. The list holds the
        reason a caller can act on, so it is checked first; the generic text
        is only used when no specific reason exists.

        Parameters
        ----------
        response : requests.Response
            The failed HTTP response.

        Returns
        -------
        str
            The most specific message available.
        """
        try:
            error_data = response.json()
        except Exception:
            return f"HTTP {response.status_code}: Failed to parse error response."

        if isinstance(error_data, dict):
            details = [
                detail
                for detail in (
                    err.get("developerMessage") or err.get("defaultUserMessage")
                    for err in (error_data.get("errors") or [])
                    if isinstance(err, dict)
                )
                if detail
            ]
            if details:
                return f"Validation Error: {'; '.join(details)}"

            if "developerMessage" in error_data:
                return f"Fineract Error: {error_data['developerMessage']}"

        return f"Error {response.status_code}: {response.text}"

    def _parse_success_response(self, response: requests.Response) -> Any:
        """Parse a 2xx Fineract response without misreporting empty bodies as network errors.

        A ``204 No Content`` or empty 2xx body returns ``{}`` so callers keep
        receiving a ``dict`` without hitting ``JSONDecodeError``. Non-2xx final
        responses (e.g. an empty ``302`` without ``Location``, which
        ``raise_for_status()`` does not reject) and non-empty, non-JSON 2xx
        bodies return a structured error with ``status_code``.
        """
        status_code = response.status_code
        if isinstance(status_code, int) and not isinstance(status_code, bool) and not (200 <= status_code < 300):
            return {
                "error": self._parse_fineract_error(response),
                "status_code": status_code,
            }
        if status_code == 204 or response.content == b"":
            return {}
        try:
            return response.json()
        except (requests.exceptions.JSONDecodeError, ValueError):
            if isinstance(response.text, str) and not response.text.strip():
                return {}
            return {
                "error": f"Invalid JSON response from Fineract (HTTP {status_code})",
                "status_code": status_code,
            }

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: Optional[dict] = None,
        json_payload: Any = None,
        data: Any = None,
        files: Any = None,
        include_content_type: bool = True,
    ) -> Any:
        """Execute an HTTP request against Fineract with shared logging and error handling."""
        try:
            url = self._build_url(endpoint)
        except ValueError as e:
            return {"error": str(e)}

        logger.info("Executing %s: %s", method, url)
        if method in ("POST", "PUT") and json_payload is not None:
            # Field names only: payloads carry client names, phone numbers and ID
            # document numbers, which must not end up in the server logs
            logger.info("Payload fields: %s", ", ".join(sorted(json_payload)) if isinstance(json_payload, dict) else "-")

        headers = self._get_headers()
        if not include_content_type:
            headers.pop("Content-Type", None)

        try:
            response = self._get_session().request(
                method,
                url,
                headers=headers,
                auth=(self.username, self.password),
                params=params,
                json=json_payload,
                data=data,
                files=files,
                verify=self.verify_ssl,
                timeout=self.timeout,
            )
            response.raise_for_status()
            return self._parse_success_response(response)
        except requests.exceptions.RequestException as e:
            if e.response is not None:
                # Carry the HTTP status alongside the message: without it, a
                # 503 that happens to say "not available" is indistinguishable
                # from a genuine 404 and gets reported as "not found".
                # Named status_code, not status: Fineract payloads carry
                # `status` as an object, and wrappers call
                # .get("status", {}).get("value", "") on them.
                return {
                    "error": self._parse_fineract_error(e.response),
                    "status_code": e.response.status_code,
                }
            return {"error": f"Connection failed: {str(e)}"}

    def execute_get(self, endpoint: str, params: Optional[dict] = None):
        """Executes a standard GET request."""
        return self._request("GET", endpoint, params=params)

    def execute_post(self, endpoint: str, payload: dict):
        """Executes a POST request (for creating records)."""
        return self._request("POST", endpoint, json_payload=payload)

    def execute_multipart(
        self, endpoint: str, form: dict, file: Union[str, bytes], filename: Optional[str] = None
    ) -> dict:
        """Executes a multipart POST (file upload, e.g. client documents).

        `form` carries the string fields Fineract expects alongside the file
        (name/description); the file goes out under the part name `file`,
        which is what Fineract's document upload endpoints read.

        `file` is the assessed capture — the exact bytes the capture gate
        judged (a path is still accepted and opened here). The gate-then-upload
        flow passes the assessed bytes, so assessment and upload run on the
        same content and the upload never re-opens a mutable path: a capture
        that changed between the gate read and the upload cannot reach Fineract
        unassessed (no TOCTOU).

        The Content-Type header is deliberately left out: the boundary a
        multipart body is framed with only exists once requests encodes it.
        Everything else (tenant header, auth, timeout, TLS behaviour, error
        shape) matches the other executors.
        """
        if isinstance(file, (bytes, bytearray)):
            file_obj: Any = io.BytesIO(bytes(file))
            upload_name = filename or "capture"
        else:
            file_obj = file
            upload_name = filename or os.path.basename(file)
        return self._request(
            "POST",
            endpoint,
            data=form,
            files={"file": (upload_name, file_obj)},
            include_content_type=False,
        )

    def execute_put(self, endpoint: str, payload: dict):
        """Executes a PUT request (for updating records)."""
        return self._request("PUT", endpoint, json_payload=payload)

    def execute_delete(self, endpoint: str):
        """Executes a DELETE request (for closing/withdrawing records)."""
        return self._request("DELETE", endpoint)


# Initialize the global, stateless adapter instance
fineract_client = FineractAdapter()


# --- DIAGNOSTIC TEST ---
if __name__ == "__main__":
    print("\n" + "="*50)
    print(" INITIATING FINERACT ADAPTER DIAGNOSTICS")
    print("="*50)

    # Test 1: Ping the Users endpoint to verify auth and SSL bypass
    print("\n[Test 1] Fetching System Users...")
    result = fineract_client.execute_get("users")

    if "error" in result:
        logger.error(f"Diagnostics Failed: {result['error']}")
        print("\nERROR: Make sure your Docker container is fully running and .env is correct.")
    else:
        logger.info("Connection Successful!")
        print(f" Found {len(result)} users in the Fineract Database.")
        if len(result) > 0:
            print(f" First User ID: {result[0].get('id')} | Username: {result[0].get('username')}")
    print("\n" + "="*50 + "\n")
