// Copyright since 2025 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/mark3labs/mcp-go/mcp"
)

type BulkDef struct {
	Name          string
	Description   string
	Method        string
	EndpointURL   string
	ResultSummary string
}

func (r *Registry) RegisterBulkTools() {
	approveSavings := BulkDef{
		Name:          "bulk_approve_savings",
		Description:   "Approve pending savings applications only. Use activate_savings separately to activate each approved account.",
		Method:        "POST",
		EndpointURL:   "savingsaccounts/%v?command=approve",
		ResultSummary: "This batch sends savings approval requests only. Activation is separate.",
	}
	legacyApproveSavings := approveSavings
	legacyApproveSavings.Name = "bulk_approve_and_activate_savings"
	legacyApproveSavings.Description = "Deprecated alias for bulk_approve_savings. " + approveSavings.Description

	bulkDefs := []BulkDef{
		{Name: "bulk_search_clients", Description: "Search multiple client names concurrently", Method: "GET", EndpointURL: "search"},
		{Name: "bulk_get_loan_status", Description: "Get loan details for multiple loans concurrently", Method: "GET", EndpointURL: "loans/%v"},
		{Name: "bulk_disburse_loans", Description: "Disburse multiple loans concurrently", Method: "POST", EndpointURL: "loans/%v?command=disburse"},
		{Name: "bulk_make_repayments", Description: "Make loop repayments concurrently", Method: "POST", EndpointURL: "loans/%v/transactions?command=repayment"},
		{Name: "bulk_activate_clients", Description: "Activate multiple clients concurrently", Method: "POST", EndpointURL: "clients/%v?command=activate"},
		{Name: "bulk_get_savings_balances", Description: "Get savings details concurrently", Method: "GET", EndpointURL: "savingsaccounts/%v"},
		{Name: "bulk_apply_fees", Description: "Apply fees to multiple loans simultaneously", Method: "POST", EndpointURL: "loans/%v/charges"},
		{Name: "bulk_close_accounts", Description: "Close multiple savings accounts concurrently", Method: "POST", EndpointURL: "savingsaccounts/%v?command=close"},
		{Name: "bulk_create_savings_accounts", Description: "Create multiple savings accounts concurrently", Method: "POST", EndpointURL: "savingsaccounts"},
		approveSavings,
		legacyApproveSavings,
		{Name: "bulk_deposit_savings", Description: "Deposit into multiple savings concurrently", Method: "POST", EndpointURL: "savingsaccounts/%v/transactions?command=deposit"},
	}

	for _, d := range bulkDefs {
		tool := mcp.NewTool(d.Name,
			mcp.WithDescription(d.Description),
			mcp.WithString("requests", mcp.Required(), mcp.Description("A JSON array of parameter block objects corresponding to the single operation parameters.")),
		)

		def := d
		hasPathID := strings.Contains(def.EndpointURL, "%v")
		r.Server.AddTool(tool, func(ctx context.Context, req mcp.CallToolRequest) (*mcp.CallToolResult, error) {

			args, ok := req.Params.Arguments.(map[string]interface{})
			if !ok {
				return mcp.NewToolResultError("Arguments must be a valid JSON object"), nil
			}

			requestsRaw, ok := args["requests"].(string)
			if !ok {
				return mcp.NewToolResultError("Missing 'requests' parameter as stringified JSON array"), nil
			}

			var payloadArray []map[string]interface{}
			if err := json.Unmarshal([]byte(requestsRaw), &payloadArray); err != nil {
				return mcp.NewToolResultError("Failed to parse 'requests' array JSON: " + err.Error()), nil
			}

			var wg sync.WaitGroup
			results := make([]string, len(payloadArray))
			var errorsFound atomic.Bool

			for i, payload := range payloadArray {
				wg.Add(1)
				go func(idx int, p map[string]interface{}) {
					defer wg.Done()

					endpoint := def.EndpointURL
					queryParams := make(map[string]string)
					bodyParams := make(map[string]interface{})

					if hasPathID {
						idVal := p["clientId"]
						if idVal == nil {
							idVal = p["loanId"]
						}
						if idVal == nil {
							idVal = p["savingsId"]
						}
						if idVal == nil {
							idVal = p["groupId"]
						}

						if idVal != nil {
							endpoint = strings.Replace(endpoint, "%v", fmt.Sprintf("%v", idVal), 1)
						}
					}

					if def.Method == "GET" {
						for k, v := range p {
							queryParams[k] = fmt.Sprintf("%v", v)
						}
					} else {
						for k, v := range p {
							// Collection endpoints need identifiers in the body, such as the
							// owner of a new savings account.
							if hasPathID && (k == "clientId" || k == "loanId" || k == "savingsId" || k == "groupId") {
								continue
							}
							bodyParams[k] = v
						}
					}

					respData, err := r.Fineract.DoRequest(def.Method, endpoint, bodyParams, queryParams)
					if err != nil {
						results[idx] = fmt.Sprintf("Error on index %d: %v", idx, err)
						errorsFound.Store(true)
					} else {
						results[idx] = string(respData)
					}
				}(i, payload)
			}

			wg.Wait()

			summary := def.ResultSummary
			if summary == "" {
				summary = "Executed " + def.Name + "."
			}
			message := summary + " Result: [" + strings.Join(results, ",") + "]"
			if errorsFound.Load() {
				return mcp.NewToolResultError("Bulk execution completed with errors. " + message), nil
			}
			return mcp.NewToolResultText("SUCCESS: " + message), nil
		})
	}
}

func (r *Registry) RegisterNativeBulkTools() {
	defs := r.GetNativeBulkToolDefs()
	r.registerTools(defs)
}

func (r *Registry) GetNativeBulkToolDefs() []BaseToolDef {
	return []BaseToolDef{
		{
			Name:        "bulk_get_client_profiles",
			Description: "Fetch full details for multiple Client IDs in parallel (Go-Native)",
			Handler: func(ctx context.Context, req mcp.CallToolRequest) (*mcp.CallToolResult, error) {
				args := req.GetArguments()
				clientIdsRaw, ok := args["clientIds"].([]any)
				if !ok {
					return mcp.NewToolResultError("clientIds must be an array of numbers"), nil
				}

				var wg sync.WaitGroup
				results := make([]string, len(clientIdsRaw))
				var mu sync.Mutex

				for i, idRaw := range clientIdsRaw {
					wg.Add(1)
					go func(idx int, id interface{}) {
						defer wg.Done()
						endpoint := fmt.Sprintf("clients/%v", id)
						respData, err := r.Fineract.DoRequest("GET", endpoint, nil, nil)
						
						mu.Lock()
						if err != nil {
							results[idx] = fmt.Sprintf(`{"id": %v, "error": "%v"}`, id, err)
						} else {
							results[idx] = string(respData)
						}
						mu.Unlock()
					}(i, idRaw)
				}
				wg.Wait()
				return mcp.NewToolResultText("[" + strings.Join(results, ",") + "]"), nil
			},
			Params: []ToolParam{
				{Name: "clientIds", Description: "Array of Client IDs to fetch", Type: "array", Required: true},
			},
		},
		{
			Name:        "bulk_get_loan_summaries",
			Description: "Fetch status and details for multiple Loan IDs in parallel (Go-Native)",
			Handler: func(ctx context.Context, req mcp.CallToolRequest) (*mcp.CallToolResult, error) {
				args := req.GetArguments()
				loanIdsRaw, ok := args["loanIds"].([]any)
				if !ok {
					return mcp.NewToolResultError("loanIds must be an array of numbers"), nil
				}

				var wg sync.WaitGroup
				results := make([]string, len(loanIdsRaw))
				var mu sync.Mutex

				for i, idRaw := range loanIdsRaw {
					wg.Add(1)
					go func(idx int, id interface{}) {
						defer wg.Done()
						endpoint := fmt.Sprintf("loans/%v", id)
						respData, err := r.Fineract.DoRequest("GET", endpoint, nil, nil)
						
						mu.Lock()
						if err != nil {
							results[idx] = fmt.Sprintf(`{"id": %v, "error": "%v"}`, id, err)
						} else {
							results[idx] = string(respData)
						}
						mu.Unlock()
					}(i, idRaw)
				}
				wg.Wait()
				return mcp.NewToolResultText("[" + strings.Join(results, ",") + "]"), nil
			},
			Params: []ToolParam{
				{Name: "loanIds", Description: "Array of Loan IDs to fetch", Type: "array", Required: true},
			},
		},
		{
			Name:        "bulk_search_clients_parallel",
			Description: "Search for multiple name fragments concurrently (Go-Native)",
			Handler: func(ctx context.Context, req mcp.CallToolRequest) (*mcp.CallToolResult, error) {
				args := req.GetArguments()
				queriesRaw, ok := args["queries"].([]any)
				if !ok {
					return mcp.NewToolResultError("queries must be an array of strings"), nil
				}

				var wg sync.WaitGroup
				results := make([]string, len(queriesRaw))
				var mu sync.Mutex

				for i, queryRaw := range queriesRaw {
					wg.Add(1)
					go func(idx int, q interface{}) {
						defer wg.Done()
						queryParams := map[string]string{"displayName": fmt.Sprintf("%v", q)}
						respData, err := r.Fineract.DoRequest("GET", "clients", nil, queryParams)
						
						mu.Lock()
						if err != nil {
							results[idx] = fmt.Sprintf(`{"query": "%v", "error": "%v"}`, q, err)
						} else {
							results[idx] = string(respData)
						}
						mu.Unlock()
					}(i, queryRaw)
				}
				wg.Wait()
				return mcp.NewToolResultText("[" + strings.Join(results, ",") + "]"), nil
			},
			Params: []ToolParam{
				{Name: "queries", Description: "Array of search strings", Type: "array", Required: true},
			},
		},
		{
			Name:        "bulk_apply_charges_to_batch",
			Description: "Apply a single charge to multiple clients concurrently (Go-Native)",
			Handler: func(ctx context.Context, req mcp.CallToolRequest) (*mcp.CallToolResult, error) {
				args := req.GetArguments()
				clientIdsRaw, ok := args["clientIds"].([]any)
				chargeId, ok2 := args["chargeId"].(float64)
				if !ok || !ok2 {
					return mcp.NewToolResultError("Missing clientIds (array) or chargeId (number)"), nil
				}

				var wg sync.WaitGroup
				results := make([]string, len(clientIdsRaw))
				var mu sync.Mutex

				body := map[string]interface{}{
					"chargeId": chargeId,
					"amount":   args["amount"],
					"dueDate":  args["dueDate"],
				}

				for i, idRaw := range clientIdsRaw {
					wg.Add(1)
					go func(idx int, id interface{}) {
						defer wg.Done()
						endpoint := fmt.Sprintf("clients/%v/charges", id)
						respData, err := r.Fineract.DoRequest("POST", endpoint, body, nil)
						
						mu.Lock()
						if err != nil {
							results[idx] = fmt.Sprintf(`{"clientId": %v, "error": "%v"}`, id, err)
						} else {
							results[idx] = string(respData)
						}
						mu.Unlock()
					}(i, idRaw)
				}
				wg.Wait()
				return mcp.NewToolResultText("[" + strings.Join(results, ",") + "]"), nil
			},
			Params: []ToolParam{
				{Name: "clientIds", Description: "Array of Client IDs", Type: "array", Required: true},
				{Name: "chargeId", Description: "ID of the charge to apply", Type: "number", Required: true},
				{Name: "amount", Description: "Optional amount override", Type: "number", Required: false},
				{Name: "dueDate", Description: "Optional due date", Type: "string", Required: false},
			},
		},
		{
			Name:        "bulk_make_repayments_native",
			Description: "Submit multiple parallel loan repayments. MISSION CRITICAL: Use the exact amount from the human prompt. Do NOT adjust based on outstanding balances.",
			Handler: func(ctx context.Context, req mcp.CallToolRequest) (*mcp.CallToolResult, error) {
				args := req.GetArguments()
				repaymentsRaw, ok := args["repayments"].([]any)
				if !ok {
					return mcp.NewToolResultError("repayments must be an array of objects"), nil
				}

				var wg sync.WaitGroup
				results := make([]string, len(repaymentsRaw))
				var mu sync.Mutex

				sem := make(chan struct{}, 10)
				today := time.Now().Format("2006-01-02")

				for i, repRaw := range repaymentsRaw {
					wg.Add(1)
					rep, ok := repRaw.(map[string]interface{})
					if !ok {
						results[i] = `{"error": "Invalid repayment object"}`
						wg.Done()
						continue
					}

					go func(idx int, p map[string]interface{}) {
						defer wg.Done()
						sem <- struct{}{}
						defer func() { <-sem }()

						loanId := p["loanId"]
						amountRaw := p["amount"]
						date := p["transactionDate"]

						if date == nil || date == "" {
							date = today
						}

						amount, err := FormatAmount(amountRaw)
						if err != nil {
							mu.Lock()
							results[idx] = fmt.Sprintf(`{"loanId": %v, "error": "Invalid amount: %v"}`, loanId, err)
							mu.Unlock()
							return
						}

						body := map[string]interface{}{
							"transactionDate": date,
							"transactionAmount": amount,
							"dateFormat":      "yyyy-MM-dd",
							"locale":          "en",
						}
						
						endpoint := fmt.Sprintf("loans/%v/transactions?command=repayment", loanId)
						respData, err := r.Fineract.DoRequest("POST", endpoint, body, nil)
						
						mu.Lock()
						if err != nil {
							results[idx] = fmt.Sprintf(`{"loanId": %v, "error": "%v"}`, loanId, err)
						} else {
							results[idx] = string(respData)
						}
						mu.Unlock()
					}(i, rep)
				}
				wg.Wait()
				return mcp.NewToolResultText("SUCCESS: Executed bulk_make_repayments_native. Results: [" + strings.Join(results, ",") + "]"), nil
			},
			Params: []ToolParam{
				{Name: "repayments", Description: "Array of objects. MISSION CRITICAL: Each 'amount' field MUST be the exact numeric value from the human prompt. IGNORE backend due amounts.", Type: "array", Required: true},
			},
		},
	}
}
