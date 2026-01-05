#!/usr/bin/env python3
"""
Calculate bestselling scores from Shopify orders and update Vespa.

This script:
1. Fetches Shopify orders from the last N days
2. Calculates normalized bestselling scores (0-100) based on sales volume
3. Outputs Vespa partial update JSONL for feeding

Usage:
    # Generate Vespa partial updates for last 30 days
    python3 scripts/update-bestselling-vespa.py \
        --days 30 \
        --output /tmp/bestselling-updates.jsonl

    # Feed to Vespa (requires mTLS certs)
    vespa feed /tmp/bestselling-updates.jsonl

Environment Variables:
    SHOPIFY_STORE_URL - Your Shopify store URL
    SHOPIFY_API_TOKEN - Admin API access token
    SHOPIFY_API_VERSION - (Optional) Defaults to "2025-10"
"""

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional, Tuple

import requests


class ShopifyClient:
    """Client for Shopify GraphQL Admin API."""

    def __init__(
        self,
        store_url: str,
        access_token: str,
        api_version: str = "2025-10"
    ):
        self.store_url = store_url.rstrip('/')
        self.access_token = access_token
        self.api_version = api_version
        self.graphql_url = f"{self.store_url}/admin/api/{api_version}/graphql.json"
        self.session = requests.Session()
        self.session.headers.update({
            'X-Shopify-Access-Token': self.access_token,
            'Content-Type': 'application/json',
        })

    def graphql(self, query: str, variables: Optional[Dict] = None) -> Dict:
        """Execute a GraphQL query."""
        response = self.session.post(
            self.graphql_url,
            json={'query': query, 'variables': variables or {}}
        )
        response.raise_for_status()
        data = response.json()

        if 'errors' in data:
            raise Exception(f"GraphQL errors: {data['errors']}")

        return data.get('data', {})


class BestsellingCalculator:
    """Calculate bestselling scores from Shopify order data."""

    def __init__(self, shopify_client: ShopifyClient):
        self.shopify = shopify_client
        self.product_sales = defaultdict(int)  # product_id -> quantity sold
        self.product_handles = {}  # product_id -> handle (for display)

    def fetch_orders(self, days: int = 30, status: str = "any") -> int:
        """
        Fetch orders from the last N days and aggregate sales by product handle.

        Args:
            days: Number of days to look back
            status: Order status filter (any, open, closed, cancelled)

        Returns:
            Number of orders processed
        """
        print(f"\n{'='*70}")
        print(f"FETCHING ORDERS FROM LAST {days} DAYS")
        print(f"{'='*70}\n")

        end_date = datetime.utcnow()
        start_date = end_date - timedelta(days=days)
        start_str = start_date.strftime('%Y-%m-%dT%H:%M:%SZ')

        print(f"Start date: {start_str}")
        print(f"End date:   {end_date.strftime('%Y-%m-%dT%H:%M:%SZ')}")
        print(f"Status:     {status}\n")

        query = """
        query FetchOrders($cursor: String, $query: String!) {
          orders(first: 250, after: $cursor, query: $query) {
            edges {
              cursor
              node {
                id
                name
                createdAt
                lineItems(first: 100) {
                  edges {
                    node {
                      quantity
                      product {
                        id
                        handle
                      }
                    }
                  }
                }
              }
            }
            pageInfo {
              hasNextPage
            }
          }
        }
        """

        query_parts = [f"created_at:>={start_str}"]
        if status != "any":
            query_parts.append(f"status:{status}")
        query_string = " AND ".join(query_parts)

        cursor = None
        order_count = 0
        line_item_count = 0

        while True:
            variables = {'cursor': cursor, 'query': query_string}

            try:
                data = self.shopify.graphql(query, variables)
                orders = data.get('orders', {})
                edges = orders.get('edges', [])

                if not edges:
                    break

                for edge in edges:
                    cursor = edge['cursor']
                    order = edge['node']
                    order_count += 1

                    for item_edge in order.get('lineItems', {}).get('edges', []):
                        item = item_edge['node']
                        product = item.get('product')

                        if product and product.get('id'):
                            # Extract numeric ID from GID (gid://shopify/Product/123 -> 123)
                            gid = product['id']
                            product_id = gid.split('/')[-1] if '/' in gid else gid
                            handle = product.get('handle', '')
                            quantity = item.get('quantity', 0)

                            self.product_sales[product_id] += quantity
                            self.product_handles[product_id] = handle
                            line_item_count += 1

                if order_count % 500 == 0:
                    print(f"  Processed {order_count} orders, {line_item_count} line items...")

                page_info = orders.get('pageInfo', {})
                if not page_info.get('hasNextPage'):
                    break

                time.sleep(0.5)  # Rate limiting

            except Exception as e:
                print(f"Error fetching orders: {e}")
                break

        print(f"\nFetched {order_count} orders with {line_item_count} line items")
        print(f"Found sales for {len(self.product_sales)} unique products\n")

        return order_count

    def calculate_scores(self) -> Dict[str, Tuple[int, float]]:
        """
        Calculate normalized bestselling scores (0-100).

        Returns:
            Dict mapping product_id -> (quantity, normalized_score)
        """
        if not self.product_sales:
            print("No sales data found - all scores will be 0")
            return {}

        max_sales = max(self.product_sales.values())
        min_sales = min(self.product_sales.values())

        print(f"Sales range: {min_sales} - {max_sales} units\n")

        scores = {}
        for product_id, quantity in self.product_sales.items():
            if max_sales == 0:
                normalized = 0.0
            elif max_sales == min_sales:
                normalized = 50.0
            else:
                normalized = ((quantity - min_sales) / (max_sales - min_sales)) * 100.0

            scores[product_id] = (quantity, normalized)

        return scores

    def export_vespa_updates(
        self,
        scores: Dict[str, Tuple[int, float]],
        output_file: str
    ):
        """
        Export Vespa partial update JSONL file.

        Args:
            scores: Dict mapping product_id -> (quantity, normalized_score)
            output_file: Output JSONL file path
        """
        print(f"{'='*70}")
        print(f"EXPORTING VESPA PARTIAL UPDATES")
        print(f"{'='*70}\n")

        print(f"Output file: {output_file}")
        print(f"Products:    {len(scores)}\n")

        Path(output_file).parent.mkdir(parents=True, exist_ok=True)

        with open(output_file, 'w', encoding='utf-8') as f:
            for product_id, (quantity, score) in scores.items():
                # Vespa partial update format - use numeric product ID
                update_doc = {
                    'update': f'id:shopify:product::{product_id}',
                    'fields': {
                        'bestselling_score': {'assign': round(score, 2)},
                        'bestselling_quantity': {'assign': quantity}
                    }
                }
                f.write(json.dumps(update_doc) + '\n')

        file_size_kb = Path(output_file).stat().st_size / 1024
        print(f"Exported {len(scores)} updates ({file_size_kb:.1f} KB)\n")

        # Print top 10 bestsellers
        print("Top 10 Bestselling Products:")
        print(f"{'-'*70}")
        sorted_products = sorted(
            scores.items(),
            key=lambda x: x[1][0],
            reverse=True
        )[:10]

        for i, (product_id, (quantity, score)) in enumerate(sorted_products, 1):
            handle = self.product_handles.get(product_id, product_id)
            print(f"{i:2}. {handle[:50]:50} | {quantity:4} units | score: {score:6.2f}")
        print(f"{'-'*70}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Calculate bestselling scores and generate Vespa updates"
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Number of days to look back for sales data (default: 30)"
    )
    parser.add_argument(
        "--status",
        choices=["any", "open", "closed", "cancelled"],
        default="any",
        help="Order status filter (default: any)"
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Output Vespa update JSONL file path"
    )

    args = parser.parse_args()

    store_url = os.getenv('SHOPIFY_STORE_URL')
    access_token = os.getenv('SHOPIFY_API_TOKEN')
    api_version = os.getenv('SHOPIFY_API_VERSION', '2025-10')

    if not store_url or not access_token:
        print("Error: SHOPIFY_STORE_URL and SHOPIFY_API_TOKEN must be set")
        sys.exit(1)

    print(f"\n{'#'*70}")
    print("# BESTSELLING SCORE CALCULATOR FOR VESPA")
    print(f"# Period: Last {args.days} days")
    print(f"{'#'*70}")

    try:
        shopify = ShopifyClient(store_url, access_token, api_version)
        calculator = BestsellingCalculator(shopify)

        order_count = calculator.fetch_orders(days=args.days, status=args.status)

        if order_count == 0:
            print("No orders found in the specified period")
            sys.exit(0)

        scores = calculator.calculate_scores()

        if not scores:
            print("No sales data to export")
            sys.exit(0)

        calculator.export_vespa_updates(scores, args.output)

        print(f"{'#'*70}")
        print("# COMPLETE")
        print(f"{'#'*70}\n")
        print(f"Output: {args.output}")
        print(f"\nTo feed to Vespa:")
        print(f"  vespa feed {args.output}")

    except Exception as e:
        print(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
