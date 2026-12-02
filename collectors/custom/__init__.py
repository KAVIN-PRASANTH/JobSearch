"""Custom career website scrapers (BeautifulSoup HTML & Playwright browser)."""

from collectors.custom.browser_scraper import PlaywrightCareerScraper
from collectors.custom.html_scraper import HTMLCareerScraper

__all__ = ["HTMLCareerScraper", "PlaywrightCareerScraper"]

