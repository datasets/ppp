#!/usr/bin/env python3
import logging
from os import path, makedirs

# External modules.
from lxml import etree
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

session = requests.Session()
session.headers['User-Agent'] = 'datahub-commons-refresh/1.0 (+https://github.com/datasets; hello@datahub.io)'
session.mount('https://', HTTPAdapter(max_retries=Retry(
    total=5, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504])))

logger = logging.getLogger()

class WorldBankAPIXML:
    '''
    The World Bank API:
    * Returns a status of 200 if a requested page is out of range
    * Does not provide a next link etc.
    '''
    def __init__(self, endpoint):
        self.base_url = 'https://api.worldbank.org/v2'
        self.endpoint = '/'.join([self.base_url, endpoint])
        self.payload = { 'format': 'xml', 'page': 1, 'per_page': 100 }
        self.pages = 0

    def get_page(self, page):
        self.payload['page'] = page
        res = session.get(self.endpoint, params=self.payload, timeout=60)
        res.raise_for_status()
        return res.content

    def get_pages(self, content):
        tree = etree.fromstring(content)
        pages = tree.get('pages')
        return int(pages)

    def list(self):
        content = self.get_page(1)
        self.pages = self.get_pages(content)
        return content if self.pages > 0 else None

    def list_next(self):
        next_page = self.payload['page'] + 1
        return self.get_page(next_page) if next_page <= self.pages else None

class CountriesEndpoint:
    '''The World Bank API: Countries Endpoint'''
    def __init__(self):
        self.endpoint = 'countries'
        self.tag = '{http://www.worldbank.org}country'
        self.ns = {'wb': 'http://www.worldbank.org'}

    def get_context(self, xml):
        root = etree.fromstring(xml)
        return root.iter(tag=self.tag)

    def get_region(self, element):
        return element.find('wb:region', namespaces=self.ns).attrib['id']

    def get_name(self, element):
        return element.find('wb:name', namespaces=self.ns).text

    def get_id(self, element):
        # Indicator data is keyed by the ISO-2 code; the v2 API's country id is ISO-3
        iso2 = element.find('wb:iso2Code', namespaces=self.ns)
        return iso2.text if iso2 is not None else element.attrib['id']

    def get_country(self, element):
        country = []
        if self.get_region(element) != 'NA':
            # A "country" with a region of NA is itself a region.
            country.append(self.get_id(element))
            country.append(self.get_name(element))
        return country

    def list_all(self, **kwargs):
        wb = WorldBankAPIXML(self.endpoint)
        content = wb.list()
        while content:
            context = self.get_context(content)
            for element in context:
                country = self.get_country(element)
                if country:
                    yield country
            content = wb.list_next()

def setup():
    if not path.exists('tmp'):
        makedirs('tmp')
    if not path.exists('data'):
        makedirs('data')

def safe_filename(string):
    return ''.join([c for c in string if c.isalpha()]).lower()

INDICATOR = 'PA.NUS.PPP'
ALL_FILE = path.join('tmp', 'all.xml')

def retrieve():
    '''
    Retrieve our data from the World Bank API in one request (one request per
    country was slow and flaky from Actions)
    '''
    endpoint = '/'.join(['countries', 'all', 'indicators', INDICATOR])
    wb = WorldBankAPIXML(endpoint)
    wb.payload['per_page'] = 30000
    content = wb.get_page(1)
    if int(etree.fromstring(content).get('pages')) != 1:
        raise RuntimeError('World Bank API returned more than one page; raise per_page')
    with open(ALL_FILE, 'wb') as file:
        file.write(content)

def xml_to_csv():
    '''
    Keep only countries (not regional/income aggregates) and transform to CSV-like text.
    '''
    countries = {id for id, name in CountriesEndpoint().list_all()}
    if len(countries) < 150:
        raise RuntimeError('Only {} countries listed by the World Bank API'.format(len(countries)))
    ns = {'wb': 'http://www.worldbank.org'}
    doc = etree.parse(ALL_FILE)
    root = doc.getroot()
    for el in root.findall('wb:data', namespaces=ns):
        if el.find('wb:country', namespaces=ns).get('id') not in countries:
            root.remove(el)
    xslt = path.join('scripts/xslt', 'pa-nus-ppp.xslt')
    transform = etree.XSLT(etree.parse(xslt))
    yield transform(doc)

def extract():
    '''
    Extract data from the source data files in `./tmp` and write to `./data`
    '''
    filename = 'ppp-gdp.csv'
    dest = path.join('data', filename)
    header = 'Country,Country ID,Year,PPP'
    with open(dest, 'wb') as file:
        logger.info("Writing {filename}".format(filename=filename))
        file.write((header + '\n').encode('utf-8'))
        for data in xml_to_csv():
            file.write(data)

def process():
    setup()
    retrieve()
    extract()

if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    process()
