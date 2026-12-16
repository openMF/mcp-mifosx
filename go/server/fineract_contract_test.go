// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package server

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"slices"
	"sort"
	"strings"
	"testing"

	"github.com/mark3labs/mcp-go/client"
	"github.com/mark3labs/mcp-go/mcp"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

type writeContract struct {
	Operations map[string]contractOperation `json:"operations"`
}

type contractOperation struct {
	Method       string             `json:"method"`
	Path         string             `json:"path"`
	Command      string             `json:"command"`
	Allowed      []string           `json:"allowed"`
	Required     []string           `json:"required"`
	TenantIDs    []string           `json:"tenant_ids"`
	Forbidden    map[string]string  `json:"forbidden"`
	RequiredWhen []requiredWhenRule `json:"required_when"`
	OneOfWhen    []oneOfWhenRule    `json:"one_of_when"`
}

type requiredWhenRule struct {
	If      map[string]any `json:"if"`
	Then    []string       `json:"then"`
	Message string         `json:"message"`
}

type oneOfWhenRule struct {
	If    map[string]any `json:"if"`
	Field string         `json:"field"`
	In    []any          `json:"in"`
}

type contractScenario struct {
	name       string
	tool       string
	operation  string
	args       map[string]any
	tenantArgs map[string]string
}

type capturedPost struct {
	endpoint string
	payload  map[string]any
}

func contractScenarios() []contractScenario {
	return []contractScenario{
		{
			name:       "close_client",
			tool:       "close_client",
			operation:  "client.close",
			args:       map[string]any{"clientId": 5, "closureDate": "2026-12-14", "closureReasonId": 41, "dateFormat": "yyyy-MM-dd", "locale": "en"},
			tenantArgs: map[string]string{"closureReasonId": "closureReasonId"},
		},
		{
			name:       "deposit_savings",
			tool:       "deposit_savings",
			operation:  "savings.deposit",
			args:       map[string]any{"savingsId": 8, "transactionAmount": 50, "paymentTypeId": 2, "transactionDate": "2026-12-14", "dateFormat": "yyyy-MM-dd", "locale": "en"},
			tenantArgs: map[string]string{"paymentTypeId": "paymentTypeId"},
		},
		{
			name:       "withdraw_savings",
			tool:       "withdraw_savings",
			operation:  "savings.withdrawal",
			args:       map[string]any{"savingsId": 8, "transactionAmount": 20, "paymentTypeId": 2, "transactionDate": "2026-12-14", "dateFormat": "yyyy-MM-dd", "locale": "en"},
			tenantArgs: map[string]string{"paymentTypeId": "paymentTypeId"},
		},
		{
			name:      "make_loan_repayment",
			tool:      "make_loan_repayment",
			operation: "loan.repayment",
			args:      map[string]any{"loanId": 3, "transactionAmount": 100},
		},
		{
			name:       "apply_late_fee",
			tool:       "apply_late_fee",
			operation:  "loan.add_charge",
			args:       map[string]any{"loanId": 3, "chargeId": 5, "amount": 15, "dueDate": "2026-12-14", "dateFormat": "yyyy-MM-dd", "locale": "en"},
			tenantArgs: map[string]string{"chargeId": "chargeId"},
		},
		{
			name:       "apply_savings_charge",
			tool:       "apply_savings_charge",
			operation:  "savings.add_charge",
			args:       map[string]any{"savingsId": 8, "chargeId": 7, "amount": 15, "dueDate": "2026-12-14", "dateFormat": "yyyy-MM-dd", "locale": "en"},
			tenantArgs: map[string]string{"chargeId": "chargeId"},
		},
	}
}

type knownBug struct {
	reason     string
	violations []string
}

// knownContractBugs tracks contract violations in Go tools that are not fixed on main yet.
// Keyed by "test/scenario". Only the listed violations are exempt: any other violation fails,
// and so does fixing a tool, until its entry is removed.
func knownContractBugs() map[string]knownBug {
	missingPaymentType := knownBug{
		reason: "deposit_savings and withdraw_savings do not accept or send required paymentTypeId",
		violations: []string{
			"paymentTypeId: required by Fineract, not sent",
			"paymentTypeId: selected tenant id 2 was omitted from payload",
		},
	}

	return map[string]knownBug{
		"contract/deposit_savings":      missingPaymentType,
		"contract/withdraw_savings":     missingPaymentType,
		"defaults/close_client":         {reason: "registry does not reject missing required closureReasonId before POST", violations: []string{"closureReasonId: required by Fineract, not sent"}},
		"defaults/deposit_savings":      {reason: missingPaymentType.reason, violations: []string{"paymentTypeId: required by Fineract, not sent"}},
		"defaults/withdraw_savings":     {reason: missingPaymentType.reason, violations: []string{"paymentTypeId: required by Fineract, not sent"}},
		"defaults/apply_late_fee":       {reason: "registry does not reject missing required chargeId before POST", violations: []string{"chargeId: required by Fineract, not sent"}},
		"defaults/apply_savings_charge": {reason: "registry does not reject missing required chargeId before POST", violations: []string{"chargeId: required by Fineract, not sent"}},
	}
}

// checkViolations fails the test unless problems are exactly what is expected for key.
func checkViolations(t *testing.T, bugs map[string]knownBug, key string, problems []string) {
	t.Helper()
	bug, known := bugs[key]
	if !known {
		if len(problems) > 0 {
			t.Fatalf("contract violations: %s", strings.Join(problems, "; "))
		}
		return
	}
	got := slices.Sorted(slices.Values(problems))
	want := slices.Sorted(slices.Values(bug.violations))
	if !slices.Equal(got, want) {
		t.Fatalf("known bug %q (%s): got violations %q, want %q (if the tool is fixed, remove the entry)", key, bug.reason, got, want)
	}
	t.Logf("known bug (%s): %s", bug.reason, strings.Join(problems, "; "))
}

func loadWriteContract(t *testing.T) writeContract {
	t.Helper()
	path := filepath.Join("..", "..", "contract", "fineract", "write_contract.json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read write_contract.json: %v", err)
	}
	var contract writeContract
	if err := json.Unmarshal(data, &contract); err != nil {
		t.Fatalf("parse write_contract.json: %v", err)
	}
	return contract
}

func endpointPattern(op contractOperation) *regexp.Regexp {
	path := regexp.QuoteMeta(op.Path)
	path = strings.ReplaceAll(path, regexp.QuoteMeta("{id}"), `\d+`)
	command := ""
	if op.Command != "" {
		command = regexp.QuoteMeta("?command=" + op.Command)
	}
	return regexp.MustCompile("^" + path + command + "$")
}

func isBlankOrNil(val any) bool {
	if val == nil {
		return true
	}
	if s, ok := val.(string); ok {
		return strings.TrimSpace(s) == ""
	}
	return false
}

func equalContractValue(a, b any) bool {
	af, aOK := toFloat64(a)
	bf, bOK := toFloat64(b)
	if aOK && bOK {
		return af == bf
	}
	return reflect.DeepEqual(a, b)
}

func toFloat64(v any) (float64, bool) {
	switch n := v.(type) {
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	case float64:
		return n, true
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	default:
		return 0, false
	}
}

func conditionApplies(cond map[string]any, payload map[string]any) bool {
	for key, want := range cond {
		val, exists := payload[key]
		if b, ok := want.(bool); ok && b {
			if !exists || val == nil || val == false {
				return false
			}
			if s, isStr := val.(string); isStr && strings.TrimSpace(s) == "" {
				return false
			}
			continue
		}
		if !exists || !equalContractValue(val, want) {
			return false
		}
	}
	return true
}

func contractViolations(op contractOperation, endpoint string, payload map[string]any, chosen map[string]any) []string {
	var problems []string
	if !endpointPattern(op).MatchString(endpoint) {
		expected := strings.TrimSpace(op.Path + " " + op.Command)
		problems = append(problems, fmt.Sprintf("posted to %q, expected %s", endpoint, expected))
	}

	allowed := make(map[string]bool, len(op.Allowed))
	for _, name := range op.Allowed {
		allowed[name] = true
	}
	var payloadKeys []string
	for name := range payload {
		payloadKeys = append(payloadKeys, name)
	}
	sort.Strings(payloadKeys)
	for _, name := range payloadKeys {
		if !allowed[name] {
			problems = append(problems, fmt.Sprintf("%s: not a parameter Fineract accepts here", name))
		}
	}

	for name, why := range op.Forbidden {
		if _, ok := payload[name]; ok {
			problems = append(problems, fmt.Sprintf("%s: %s", name, why))
		}
	}

	for _, rule := range op.RequiredWhen {
		if !conditionApplies(rule.If, payload) {
			continue
		}
		var missing []string
		for _, name := range rule.Then {
			if isBlankOrNil(payload[name]) {
				missing = append(missing, name)
			}
		}
		if len(missing) > 0 {
			if rule.Message != "" {
				problems = append(problems, rule.Message)
			} else {
				for _, name := range missing {
					problems = append(problems, fmt.Sprintf("%s: required by Fineract, not sent", name))
				}
			}
		}
	}

	for _, name := range op.Required {
		if isBlankOrNil(payload[name]) {
			problems = append(problems, fmt.Sprintf("%s: required by Fineract, not sent", name))
		}
	}

	for _, rule := range op.OneOfWhen {
		if !conditionApplies(rule.If, payload) {
			continue
		}
		val, exists := payload[rule.Field]
		if !exists {
			continue
		}
		matched := false
		for _, allowedVal := range rule.In {
			if equalContractValue(val, allowedVal) {
				matched = true
				break
			}
		}
		if !matched {
			problems = append(problems, fmt.Sprintf("%s=%v: Fineract only accepts %v when %v", rule.Field, val, rule.In, rule.If))
		}
	}

	for _, name := range op.TenantIDs {
		chosenVal, hasChosen := chosen[name]
		payloadVal, hasPayload := payload[name]
		if hasChosen {
			if !hasPayload {
				problems = append(problems, fmt.Sprintf("%s: selected tenant id %v was omitted from payload", name, chosenVal))
			} else if !equalContractValue(payloadVal, chosenVal) {
				problems = append(problems, fmt.Sprintf("%s=%v: the user chose %v", name, payloadVal, chosenVal))
			}
		} else if hasPayload {
			problems = append(problems, fmt.Sprintf("%s=%v: a tenant-specific id the user never chose", name, payloadVal))
		}
	}

	return problems
}

type contractRoundTripper func(*http.Request) (*http.Response, error)

func (f contractRoundTripper) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func callContractScenario(t *testing.T, sc contractScenario, withTenantIDs bool) ([]capturedPost, map[string]any, *mcp.CallToolResult) {
	t.Helper()

	var posts []capturedPost
	httpClient := &http.Client{
		Transport: contractRoundTripper(func(r *http.Request) (*http.Response, error) {
			headers := make(http.Header)
			headers.Set("Content-Type", "application/json")
			if r.Method == http.MethodPost {
				raw, err := io.ReadAll(r.Body)
				if err != nil {
					t.Fatalf("read request body: %v", err)
				}
				var payload map[string]any
				if err := json.Unmarshal(raw, &payload); err != nil {
					t.Fatalf("unmarshal request body: %v", err)
				}
				endpoint := strings.TrimPrefix(r.URL.RequestURI(), "/")
				posts = append(posts, capturedPost{endpoint: endpoint, payload: payload})
				return &http.Response{
					StatusCode: http.StatusOK,
					Header:     headers,
					Body:       io.NopCloser(bytes.NewBufferString(`{"resourceId": 1}`)),
				}, nil
			}
			return &http.Response{
				StatusCode: http.StatusNotFound,
				Header:     headers,
				Body:       io.NopCloser(bytes.NewBufferString(`{"error": "unexpected GET"}`)),
			}, nil
		}),
	}

	srv := NewMifosMcpServer(&adapter.FineractClient{BaseURL: "https://fineract.invalid", HTTP: httpClient})
	local, err := client.NewInProcessClient(srv.MCPServer)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := local.Close(); err != nil {
			t.Errorf("close MCP client: %v", err)
		}
	}()

	var init mcp.InitializeRequest
	init.Params.ProtocolVersion = mcp.LATEST_PROTOCOL_VERSION
	init.Params.ClientInfo = mcp.Implementation{Name: "fineract-contract-test", Version: "1"}
	if _, err := local.Initialize(t.Context(), init); err != nil {
		t.Fatal(err)
	}

	args := make(map[string]any, len(sc.args))
	chosen := make(map[string]any)
	for k, v := range sc.args {
		if _, isTenant := sc.tenantArgs[k]; isTenant {
			if !withTenantIDs {
				continue
			}
			chosen[sc.tenantArgs[k]] = v
		}
		args[k] = v
	}

	res, err := local.CallTool(t.Context(), mcp.CallToolRequest{
		Params: mcp.CallToolParams{Name: sc.tool, Arguments: args},
	})
	if err != nil {
		t.Fatalf("CallTool(%s) error: %v", sc.tool, err)
	}
	return posts, chosen, res
}

func TestPayloadMeetsWriteContract(t *testing.T) {
	contract := loadWriteContract(t)
	for _, sc := range contractScenarios() {
		t.Run(sc.name, func(t *testing.T) {
			op, ok := contract.Operations[sc.operation]
			if !ok {
				t.Fatalf("operation %q missing from write_contract.json", sc.operation)
			}
			posts, chosen, res := callContractScenario(t, sc, true)
			// The request count is never exempt, even for known bugs.
			if len(posts) != 1 {
				t.Fatalf("expected 1 POST, got %d (result: %+v)", len(posts), res)
			}
			problems := contractViolations(op, posts[0].endpoint, posts[0].payload, chosen)
			checkViolations(t, knownContractBugs(), "contract/"+sc.name, problems)
		})
	}
}

func TestTenantIDsNeverDefaulted(t *testing.T) {
	contract := loadWriteContract(t)
	for _, sc := range contractScenarios() {
		if len(sc.tenantArgs) == 0 {
			continue
		}
		t.Run(sc.name, func(t *testing.T) {
			op := contract.Operations[sc.operation]
			posts, _, res := callContractScenario(t, sc, false)
			// The request count is never exempt, even for known bugs.
			if len(posts) > 1 {
				t.Fatalf("expected at most 1 POST, got %d", len(posts))
			}
			var problems []string
			if len(posts) == 0 {
				if res == nil || !res.IsError {
					t.Fatalf("expected error when tenant id omitted, got %+v", res)
				}
			} else {
				problems = contractViolations(op, posts[0].endpoint, posts[0].payload, map[string]any{})
			}
			checkViolations(t, knownContractBugs(), "defaults/"+sc.name, problems)
		})
	}
}

func TestContractCheckerCatchesKnownViolations(t *testing.T) {
	contract := loadWriteContract(t)

	cases := []struct {
		name      string
		operation string
		endpoint  string
		payload   map[string]any
		chosen    map[string]any
		wantSub   string
	}{
		{
			name:      "client_charge_percent_of_amount",
			operation: "charge.create",
			endpoint:  "charges",
			payload: map[string]any{
				"name":                  "Client fee",
				"amount":                10,
				"currencyCode":          "USD",
				"chargeAppliesTo":       3,
				"chargeTimeType":        2,
				"chargeCalculationType": 2,
			},
			chosen:  map[string]any{},
			wantSub: "chargeCalculationType=2: Fineract only accepts [1]",
		},
		{
			name:      "tranche_fee_percent_of_amount",
			operation: "charge.create",
			endpoint:  "charges",
			payload: map[string]any{
				"name":                  "Tranche fee",
				"amount":                10,
				"currencyCode":          "USD",
				"chargeAppliesTo":       1,
				"chargeTimeType":        12,
				"chargeCalculationType": 2,
				"chargePaymentMode":     0,
			},
			chosen:  map[string]any{},
			wantSub: "chargeCalculationType=2: Fineract only accepts [1 5]",
		},
		{
			name:      "savings_add_charge_feeOnMonthDay_without_format",
			operation: "savings.add_charge",
			endpoint:  "savingsaccounts/8/charges",
			payload: map[string]any{
				"chargeId":      7,
				"amount":        15,
				"dueDate":       "21 November 2026",
				"dateFormat":    "dd MMMM yyyy",
				"locale":        "en",
				"feeOnMonthDay": "05-01",
			},
			chosen:  map[string]any{"chargeId": 7},
			wantSub: "feeOnMonthDay requires monthDayFormat and locale",
		},
		{
			name:      "shares_charge_invalid_time_type",
			operation: "charge.create",
			endpoint:  "charges",
			payload: map[string]any{
				"name":                  "Shares fee",
				"amount":                10,
				"currencyCode":          "USD",
				"chargeAppliesTo":       4,
				"chargeTimeType":        1,
				"chargeCalculationType": 1,
			},
			chosen:  map[string]any{},
			wantSub: "chargeTimeType=1: Fineract only accepts [13 14 15]",
		},
		{
			name:      "savings_annual_fee_missing_monthDayFormat",
			operation: "charge.create",
			endpoint:  "charges",
			payload: map[string]any{
				"name":                  "Annual fee",
				"amount":                10,
				"currencyCode":          "USD",
				"chargeAppliesTo":       2,
				"chargeTimeType":        6,
				"chargeCalculationType": 1,
				"feeOnMonthDay":         "01 January",
			},
			chosen:  map[string]any{},
			wantSub: "monthDayFormat: required by Fineract, not sent",
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			op := contract.Operations[tc.operation]
			problems := contractViolations(op, tc.endpoint, tc.payload, tc.chosen)
			joined := strings.Join(problems, "; ")
			if !strings.Contains(joined, tc.wantSub) {
				t.Fatalf("expected violation containing %q, got: %s", tc.wantSub, joined)
			}
		})
	}
}
