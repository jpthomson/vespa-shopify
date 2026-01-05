#!/usr/bin/env python3
"""
Convert Vertex AI Retail catalog JSONL to Vespa feed format.

Usage:
    python3 convert-vertex-to-vespa.py \
        --input /path/to/retail_catalog.jsonl \
        --output /path/to/vespa-feed.jsonl
"""

import json
import argparse
import sys
from pathlib import Path
from typing import Optional, List, Dict


def extract_text_attr(attributes: dict, key: str, as_array: bool = False):
    """Extract text attribute value(s)."""
    if key not in attributes:
        return [] if as_array else None

    values = attributes[key].get('text', [])
    if as_array:
        return values
    return values[0] if values else None


def extract_number_attr(attributes: dict, key: str):
    """Extract numeric attribute value."""
    if key not in attributes:
        return None

    values = attributes[key].get('numbers', [])
    return values[0] if values else None


def convert_product(vertex_product: dict, variants: List[dict] = None) -> dict:
    """Convert a single Vertex AI product to Vespa format."""

    attrs = vertex_product.get('attributes', {})

    # Build Vespa document
    vespa_doc = {
        'put': f"id:shopify:product::{vertex_product['id']}",
        'fields': {}
    }

    fields = vespa_doc['fields']

    # Core fields
    fields['title'] = vertex_product.get('title', '')
    fields['description'] = vertex_product.get('description', '')
    fields['uri'] = vertex_product.get('uri', '')
    fields['availability'] = vertex_product.get('availability', 'OUT_OF_STOCK')

    # Brand (first from brands array)
    brands = vertex_product.get('brands', [])
    if brands:
        fields['brand'] = brands[0]

    # Categories
    categories = vertex_product.get('categories', [])
    if categories:
        fields['categories'] = categories

    # Category paths from attributes
    category_paths = extract_text_attr(attrs, 'category_paths', as_array=True)
    if category_paths:
        fields['category_paths'] = category_paths

    # Pricing and variants - extract from variants if available
    if variants:
        prices = []
        original_prices = []
        variant_array = []

        for v in variants:
            variant_obj = {
                'sku': v.get('id', ''),
                'title': v.get('title', ''),
                'availability': v.get('availability', 'OUT_OF_STOCK'),
            }

            # Extract product_type from attributes
            v_attrs = v.get('attributes', {})
            product_type = v_attrs.get('product_type', {}).get('text', [])
            if product_type:
                variant_obj['product_type'] = product_type[0].lower().replace(' ', '-')

            configurator = v_attrs.get('configurator', {}).get('text', [])
            if configurator:
                variant_obj['configurator'] = configurator[0]

            if 'priceInfo' in v:
                pi = v['priceInfo']
                if 'price' in pi:
                    variant_obj['price'] = pi['price']
                    prices.append(pi['price'])
                if 'originalPrice' in pi:
                    variant_obj['original_price'] = pi['originalPrice']
                    original_prices.append(pi['originalPrice'])

            variant_array.append(variant_obj)

        if variant_array:
            fields['variants'] = variant_array

        if prices:
            fields['price'] = min(prices)  # Use lowest variant price
        if original_prices:
            fields['original_price'] = min(original_prices)
    else:
        # Fallback to product's own priceInfo if present
        if 'priceInfo' in vertex_product:
            price_info = vertex_product['priceInfo']
            fields['price'] = price_info.get('price', 0.0)
            if 'originalPrice' in price_info:
                fields['original_price'] = price_info['originalPrice']

    # Filterable text attributes (as arrays)
    array_attrs = [
        'interior_styles', 'emotions', 'themes', 'color_palette',
        'gift_personas', 'gift_occasions', 'medium', 'suggested_size',
        'suggested_frame_color', 'rooms', 'room_placement_paths',
        'age_range', 'keywords', 'quantized_hex_codes', 'art_products',
        'color_names', 'named_entities', 'suggested_border'
    ]

    for attr in array_attrs:
        values = extract_text_attr(attrs, attr, as_array=True)
        if values:
            # Map color_palette to color_families for schema compatibility
            field_name = 'color_families' if attr == 'color_palette' else attr
            fields[field_name] = values

    # Color info from Vertex colorInfo field
    color_info = vertex_product.get('colorInfo', {})
    if color_info:
        if 'colorFamilies' in color_info and 'color_families' not in fields:
            fields['color_families'] = color_info['colorFamilies']
        if 'colors' in color_info:
            fields['colors'] = color_info['colors']

    # Single text attributes
    orientation = extract_text_attr(attrs, 'orientation')
    if orientation:
        fields['orientation'] = orientation.lower()

    source = extract_text_attr(attrs, 'source')
    if source:
        fields['source'] = source

    # Boolean attributes
    has_image = extract_text_attr(attrs, 'has_image')
    if has_image:
        fields['has_image'] = has_image.lower() == 'true'

    # Numeric attributes
    artwork_id = extract_text_attr(attrs, 'artwork_id')
    if artwork_id:
        try:
            fields['artwork_id'] = int(artwork_id)
        except ValueError:
            pass

    trending_score = extract_number_attr(attrs, 'trending_score')
    if trending_score is not None:
        fields['trending_score'] = float(trending_score)

    like_count = extract_number_attr(attrs, 'like_count')
    if like_count is not None:
        fields['like_count'] = int(like_count)

    artistic_merit_score = extract_number_attr(attrs, 'artistic_merit_score')
    if artistic_merit_score is not None:
        fields['artistic_merit_score'] = float(artistic_merit_score)

    ai_generated_likelihood = extract_number_attr(attrs, 'ai_generated_likelihood')
    if ai_generated_likelihood is not None:
        fields['ai_generated_likelihood'] = float(ai_generated_likelihood)

    meta_ads_score = extract_number_attr(attrs, 'meta_ads_score')
    if meta_ads_score is not None:
        fields['meta_ads_score'] = int(meta_ads_score)

    # Images (first image)
    images = vertex_product.get('images', [])
    if images:
        fields['image_url'] = images[0].get('uri', '')
        if 'width' in images[0]:
            fields['image_width'] = images[0]['width']
        if 'height' in images[0]:
            fields['image_height'] = images[0]['height']

    return vespa_doc


def main():
    parser = argparse.ArgumentParser(
        description='Convert Vertex AI Retail catalog to Vespa feed format'
    )
    parser.add_argument(
        '--input', '-i',
        required=True,
        help='Input Vertex AI JSONL file'
    )
    parser.add_argument(
        '--output', '-o',
        required=True,
        help='Output Vespa feed JSONL file'
    )
    parser.add_argument(
        '--limit',
        type=int,
        help='Limit number of products to convert (for testing)'
    )
    parser.add_argument(
        '--primary-only',
        action='store_true',
        help='Only convert PRIMARY products (skip VARIANTs)'
    )

    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)

    if not input_path.exists():
        print(f"Error: Input file not found: {input_path}", file=sys.stderr)
        sys.exit(1)

    output_path.parent.mkdir(parents=True, exist_ok=True)

    count = 0
    skipped = 0

    print(f"Converting {input_path} -> {output_path}")

    with open(input_path, 'r', encoding='utf-8') as infile, \
         open(output_path, 'w', encoding='utf-8') as outfile:

        current_primary = None
        current_variants = []

        for line in infile:
            if not line.strip():
                continue

            try:
                product = json.loads(line)
            except json.JSONDecodeError as e:
                print(f"Warning: Skipping invalid JSON: {e}", file=sys.stderr)
                skipped += 1
                continue

            product_type = product.get('type', 'PRIMARY')

            if product_type == 'PRIMARY':
                # Write previous PRIMARY with its variants
                if current_primary is not None:
                    vespa_doc = convert_product(current_primary, current_variants)
                    outfile.write(json.dumps(vespa_doc) + '\n')
                    count += 1

                    if count % 10000 == 0:
                        print(f"  Processed {count:,} products...")

                    if args.limit and count >= args.limit:
                        current_primary = None
                        break

                # Start new PRIMARY
                current_primary = product
                current_variants = []

            elif product_type == 'VARIANT':
                if args.primary_only:
                    # Collect variant for pricing extraction
                    current_variants.append(product)
                    skipped += 1
                else:
                    # Convert variant as standalone document
                    vespa_doc = convert_product(product)
                    outfile.write(json.dumps(vespa_doc) + '\n')
                    count += 1

        # Write last PRIMARY
        if current_primary is not None and (not args.limit or count < args.limit):
            vespa_doc = convert_product(current_primary, current_variants)
            outfile.write(json.dumps(vespa_doc) + '\n')
            count += 1

    print(f"\nDone! Converted {count:,} products ({skipped:,} skipped)")
    print(f"Output: {output_path}")


if __name__ == '__main__':
    main()
