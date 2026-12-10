"""Web fetch tool (4A): safe fetching of public pages, text extraction and caching."""

from app.integrations.web.fetcher import FetchError, PageContent, WebFetcher, get_web_fetcher

__all__ = ["FetchError", "PageContent", "WebFetcher", "get_web_fetcher"]
