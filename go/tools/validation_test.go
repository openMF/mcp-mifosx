// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package tools

import (
	"encoding/json"
	"math"
	"testing"
)

func TestFormatAmountAcceptsOrdinaryValues(t *testing.T) {
	got, err := FormatAmount(json.Number("10.5"))
	if err != nil || got != "10.50" {
		t.Fatalf("json number: %q %v", got, err)
	}
	got, err = FormatAmount("12")
	if err != nil || got != "12.00" {
		t.Fatalf("string: %q %v", got, err)
	}
	got, err = FormatAmount(3)
	if err != nil || got != "3.00" {
		t.Fatalf("int: %q %v", got, err)
	}
}

func TestFormatAmountRejectsValuesThatMustNotBePosted(t *testing.T) {
	for _, amount := range []any{nil, true, math.NaN(), math.Inf(1), "not-a-number", json.Number("1e9999")} {
		if _, err := FormatAmount(amount); err == nil {
			t.Fatalf("accepted %v", amount)
		}
	}
}
