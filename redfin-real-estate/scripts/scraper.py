#!/usr/bin/env python3
"""
Redfin Property Scraper
Queries Redfin.com for real estate listings and displays results in human-readable format.
"""

import argparse
import time
import sys
import re
from urllib.parse import quote

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from webdriver_manager.chrome import ChromeDriverManager

from bs4 import BeautifulSoup
import pandas as pd


def setup_driver():
    """Configure Chrome driver with headless options."""
    chrome_options = Options()
    chrome_options.add_argument('--headless')
    chrome_options.add_argument('--no-sandbox')
    chrome_options.add_argument('--disable-dev-shm-usage')
    chrome_options.add_argument('--disable-gpu')
    chrome_options.add_argument('--window-size=1920,1080')
    chrome_options.add_argument(
        'user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    )
    chrome_options.add_argument('--disable-blink-features=AutomationControlled')
    chrome_options.add_experimental_option('excludeSwitches', ['enable-automation'])
    chrome_options.add_experimental_option('useAutomationExtension', False)

    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=chrome_options)
    driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
    
    return driver


def build_redfin_url(location, min_price=None, max_price=None, min_beds=None, min_baths=None, property_type=None):
    """Build Redfin search URL with filters using zipcode format."""
    location = location.strip()
    
    # Check if location is a zipcode (5 digits)
    if location.isdigit() and len(location) == 5:
        base_url = f"https://www.redfin.com/zipcode/{location}"
    else:
        # Try to parse city, state format
        parts = location.split(',')
        if len(parts) >= 2:
            # Format: "City, State" or "City, State ZIP"
            city_part = parts[0].strip().replace(' ', '-')
            state_part = parts[-1].strip().split()[0]  # Get state abbrev
            base_url = f"https://www.redfin.com/zipcode/{city_part}-{state_part}"
        else:
            parts = location.split()
            if len(parts) >= 2 and len(parts[-1]) == 2:
                # Format: "City State" -> try as zipcode-style path
                city = '-'.join(parts[:-1])
                state = parts[-1]
                base_url = f"https://www.redfin.com/zipcode/{city}-{state}"
            else:
                # Fallback - just use the location as-is
                base_url = f"https://www.redfin.com/zipcode/{location.replace(' ', '-')}"
    
    filters = []
    if min_price:
        filters.append(f"minPrice={min_price}")
    if max_price:
        filters.append(f"maxPrice={max_price}")
    if min_beds:
        filters.append(f"minBeds={min_beds}")
    if min_baths:
        filters.append(f"minBaths={min_baths}")
    if property_type:
        type_map = {
            'house': 'house',
            'condo': 'condo',
            'townhouse': 'townhouse',
            'land': 'land',
            'multi-family': 'mf'
        }
        filters.append(f"propertyType={type_map.get(property_type, '')}")
    
    filter_str = '&'.join(filters) if filters else ""
    
    url = base_url
    if filter_str:
        url += f"?{filter_str}"
    
    return url


def parse_property_card(card_html):
    """Extract property data from a card's HTML."""
    soup = BeautifulSoup(card_html, 'html.parser')
    
    property_data = {}
    
    # Try to get address from aria-label first
    aria_label = soup.get('aria-label', '')
    if aria_label and 'Property at' in aria_label:
        address = aria_label.replace('Property at ', '').split(',')[0].strip()
        property_data['address'] = address
    
    # Get full address from link
    address_elem = soup.find('a', class_='bp-Homecard__Address')
    if address_elem:
        property_data['address'] = address_elem.get_text(strip=True)
    
    if not property_data.get('address'):
        property_data['address'] = 'N/A'
    
    # Get price
    price_elem = soup.find('span', class_='bp-Homecard__Price--value')
    if price_elem:
        property_data['price'] = price_elem.get_text(strip=True)
    else:
        property_data['price'] = 'N/A'
    
    # Get beds
    bed_elem = soup.find('span', class_='bp-Homecard__Stats--beds')
    if bed_elem:
        property_data['beds'] = bed_elem.get_text(strip=True).replace(' beds', '').replace(' bed', '')
    else:
        property_data['beds'] = 'N/A'
    
    # Get baths
    bath_elem = soup.find('span', class_='bp-Homecard__Stats--baths')
    if bath_elem:
        property_data['baths'] = bath_elem.get_text(strip=True).replace(' baths', '').replace(' bath', '')
    else:
        property_data['baths'] = 'N/A'
    
    # Get sqft
    sqft_elem = soup.find('span', class_='bp-Homecard__Stats--sqft')
    if sqft_elem:
        sqft_text = sqft_elem.get_text(strip=True).replace('sq ft', '').replace(',', '').strip()
        property_data['sqft'] = sqft_text
    else:
        property_data['sqft'] = 'N/A'
    
    # Get year built from JSON-LD if available
    try:
        script_elem = soup.find('script', type='application/ld+json')
        if script_elem:
            import json
            data = json.loads(script_elem.string)
            if isinstance(data, list):
                data = data[0]
            if 'dateBuilt' in data:
                property_data['year'] = str(data['dateBuilt'])
            elif 'yearBuilt' in data:
                property_data['year'] = str(data['yearBuilt'])
            else:
                property_data['year'] = 'N/A'
        else:
            property_data['year'] = 'N/A'
    except:
        property_data['year'] = 'N/A'
    
    # Get status from sash
    sash = soup.find('span', class_='bp-Homecard__Sash')
    if sash:
        property_data['status'] = sash.get_text(strip=True)
    else:
        property_data['status'] = 'Active'
    
    # Get URL
    link = soup.find('a', class_='bp-Homecard__Address')
    if link:
        href = link.get('href', '')
        property_data['url'] = 'https://www.redfin.com' + href if href.startswith('/') else href
    else:
        property_data['url'] = ''
    
    return property_data


def extract_properties_from_page(driver):
    """Extract all property cards from current page."""
    properties = []
    
    try:
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "[data-rf-test-name='basicNode-homeCard']"))
        )
    except TimeoutException:
        print("Warning: Could not find property cards. Page may not have loaded or no results found.")
        return properties
    
    time.sleep(2)
    
    soup = BeautifulSoup(driver.page_source, 'html.parser')
    
    # Use the selector that works
    cards = soup.find_all(attrs={'data-rf-test-name': 'basicNode-homeCard'})
    if not cards:
        cards = soup.find_all('div', id=lambda x: x and x.startswith('MapHomeCard'))
    
    for card in cards:
        prop = parse_property_card(str(card))
        if prop.get('address') != 'N/A' and prop.get('price') != 'N/A':
            properties.append(prop)
    
    return properties


def scrape_redfin(location, min_price=None, max_price=None, min_beds=None, min_baths=None, property_type=None, limit=10):
    """Main scraper function."""
    print(f"\n🔍 Searching Redfin for properties in: {location}")
    if min_price or max_price:
        price_range = []
        if min_price:
            price_range.append(f"${min_price:,}")
        price_range.append("to")
        if max_price:
            price_range.append(f"${max_price:,}")
        print(f"   Price range: {' '.join(price_range)}")
    if min_beds:
        print(f"   Min beds: {min_beds}+")
    if min_baths:
        print(f"   Min baths: {min_baths}+")
    if property_type:
        print(f"   Property type: {property_type}")
    print()
    
    driver = setup_driver()
    
    try:
        url = build_redfin_url(location, min_price, max_price, min_beds, min_baths, property_type)
        print(f"📍 Loading: {url}")
        
        driver.get(url)
        time.sleep(8)
        
        # Wait for cards to load first
        try:
            WebDriverWait(driver, 15).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "[data-rf-test-name='basicNode-homeCard']"))
            )
        except TimeoutException:
            pass
        
        # Check for blocking after waiting for content
        page_lower = driver.page_source.lower()
        if 'captcha' in page_lower or 'blocked' in page_lower:
            # Sometimes captcha appears but content still loads - check if we have data
            soup = BeautifulSoup(driver.page_source, 'html.parser')
            cards = soup.find_all(attrs={'data-rf-test-name': 'basicNode-homeCard'})
            if not cards:
                print("\n⚠️ Redfin is showing a block page. Trying to continue...")
                # Give it more time
                time.sleep(5)
                if 'captcha' in driver.page_source.lower() or 'blocked' in driver.page_source.lower():
                    print("\n❌ Redfin has blocked this request. Please:")
                    print("   - Wait a few minutes before trying again")
                    print("   - Try a more specific location")
                    print("   - Consider using a VPN")
                    return []
        
        properties = extract_properties_from_page(driver)
        
        print(f"📊 Found {len(properties)} properties\n")
        
        return properties[:limit]
        
    except Exception as e:
        print(f"Error during scraping: {e}")
        import traceback
        traceback.print_exc()
        return []
    finally:
        driver.quit()


def format_table(properties):
    """Format properties as a readable table."""
    if not properties:
        print("No properties found.")
        return
    
    df = pd.DataFrame(properties)
    
    cols = ['address', 'price', 'beds', 'baths', 'sqft', 'year', 'status']
    for col in cols:
        if col not in df.columns:
            df[col] = 'N/A'
    
    df = df[cols]
    
    max_addr_len = min(df['address'].str.len().max(), 50)
    df['address'] = df['address'].str[:max_addr_len]
    
    print("═" * 100)
    print(" " * 30 + "REDFIN PROPERTY SEARCH RESULTS")
    print("═" * 100)
    
    header = f"{'Address':<{max_addr_len+2}} │ {'Price':<12} │ {'Beds':<5} │ {'Baths':<6} │ {'Sqft':<8} │ {'Year':<6} │ {'Status':<10}"
    print(header)
    print("─" * 100)
    
    for _, row in df.iterrows():
        addr = row['address'][:max_addr_len]
        price = str(row['price'])[:12]
        beds = str(row['beds'])[:5]
        baths = str(row['baths'])[:6]
        sqft = str(row['sqft'])[:8]
        year = str(row['year'])[:6]
        status = str(row['status'])[:10]
        
        print(f"{addr:<{max_addr_len+2}} │ {price:<12} │ {beds:<5} │ {baths:<6} │ {sqft:<8} │ {year:<6} │ {status:<10}")
    
    print("═" * 100)
    print(f"\nTotal properties shown: {len(properties)}")
    print(f"View details: https://www.redfin.com")


def main():
    parser = argparse.ArgumentParser(description='Query Redfin for real estate listings')
    parser.add_argument('--location', required=True, help='City, zip code, or address')
    parser.add_argument('--min-price', type=int, help='Minimum price')
    parser.add_argument('--max-price', type=int, help='Maximum price')
    parser.add_argument('--min-beds', type=int, help='Minimum bedrooms')
    parser.add_argument('--min-baths', type=int, help='Minimum bathrooms')
    parser.add_argument('--property-type', choices=['house', 'condo', 'townhouse', 'land', 'multi-family'], help='Property type')
    parser.add_argument('--limit', type=int, default=10, help='Number of results (default: 10)')
    
    args = parser.parse_args()
    
    properties = scrape_redfin(
        location=args.location,
        min_price=args.min_price,
        max_price=args.max_price,
        min_beds=args.min_beds,
        min_baths=args.min_baths,
        property_type=args.property_type,
        limit=args.limit
    )
    
    if properties:
        format_table(properties)
    else:
        print("\n❌ No properties found. Try:")
        print("   - Different location format (e.g., 'Austin TX' vs '78701')")
        print("   - Broader price range")
        print("   - Fewer filters")
        sys.exit(1)


if __name__ == '__main__':
    main()
