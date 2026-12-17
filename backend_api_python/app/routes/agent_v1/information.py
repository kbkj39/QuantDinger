"""Tenant-owned information sources and item search."""
from flask import request
from lxml.etree import XMLSyntaxError
from urllib3.exceptions import HTTPError

from app.data_providers.information_feeds import discover
from app.data_providers.x_posts import preview_x_post
from app.services import information
from app.utils.agent_auth import SCOPE_R, SCOPE_W, agent_required, current_user_id
from . import agent_v1_bp
from ._helpers import clip_int, envelope, error, get_json_or_400


def _page():
    return {
        "limit": clip_int(request.args.get("limit"), default=20, lo=1, hi=50),
        "cursor": clip_int(request.args.get("cursor"), default=0, lo=0, hi=2**63-1),
    }


@agent_v1_bp.route("/information/discover", methods=["GET"])
@agent_required(SCOPE_R)
def discover_information_feeds():
    try:
        url = request.args.get("url")
        return envelope(preview_x_post(url) or discover(url))
    except (ValueError, XMLSyntaxError, HTTPError, OSError):
        return error(400, "invalid_or_unavailable_public_document")


@agent_v1_bp.route("/information/sources", methods=["GET"])
@agent_required(SCOPE_R)
def list_information_sources():
    return envelope(information.list_sources(current_user_id(), **_page()))


@agent_v1_bp.route("/information/sources", methods=["POST"])
@agent_required(SCOPE_W)
def add_information_source():
    body, err = get_json_or_400()
    if err:
        return err
    try:
        return envelope(information.add_source(current_user_id(), body))
    except (ValueError, XMLSyntaxError, HTTPError, OSError):
        return error(400, "invalid_or_unavailable_information_source")


@agent_v1_bp.route("/information/sources/<int:source_id>", methods=["PATCH"])
@agent_required(SCOPE_W)
def update_information_source(source_id):
    body, err = get_json_or_400()
    if err:
        return err
    if not 0 < source_id < 2**63:
        return error(400, "invalid_information_source_id")
    try:
        row = information.update_source(current_user_id(), source_id, body)
    except ValueError:
        return error(400, "invalid_information_source_update")
    if not row:
        return error(404, "information_source_not_found", http=404)
    return envelope(row)


@agent_v1_bp.route("/information/items", methods=["GET"])
@agent_required(SCOPE_R)
def search_information():
    keyword = request.args.get("keyword", "").strip()
    source_id = request.args.get("sourceId", type=int) if "sourceId" in request.args else 0
    if len(keyword) > 120 or "\x00" in keyword or source_id is None or not 0 <= source_id < 2**63:
        return error(400, "invalid_information_filter")
    return envelope(information.search_items(current_user_id(), keyword, source_id, **_page()))
