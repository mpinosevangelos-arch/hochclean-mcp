# Hochclean Cleaning Requests MCP adapter

Public source of the MCP adapter used by Hochclean.de, version 1.0.1.
Endpoint: https://hochclean.de/mcp (Streamable HTTP).
Documentation: https://hochclean.de/ai-assistants

The adapter exposes four tools: list_cleaning_services, quote_cleaning_request,
start_request_verification, submit_verified_request. Submission requires an
approved unchanged draft and one-time email verification. No confirmed
appointment or access to existing customers is provided.

This repository contains the MCP adapter only. Private Flask application,
CRM, database, SMTP configuration and keys are not included. The adapter
receives its catalog, validation, database, email and submission callbacks
from the private application. This is source transparency, not a standalone
installable copy of the hosted service.

[![mcptry](https://mcptry.com/badge/de.hochclean/booking)](https://mcptry.com/servers/de.hochclean/booking)
