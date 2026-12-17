// Copyright since 2025 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.

use crate::adapter::FineractAdapter;
use rmcp::schemars;
use rmcp::{ErrorData as McpError, model::{CallToolResult, ContentBlock}};
use serde_json::json;

pub fn to_result(val: serde_json::Value) -> Result<CallToolResult, McpError> {
    Ok(CallToolResult::success(vec![ContentBlock::text(serde_json::to_string_pretty(&val).unwrap_or_default())]))
}

pub fn to_err(err: anyhow::Error) -> McpError {
    McpError::internal_error(err.to_string(), None)
}

#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct ListGLAccountsReq { pub type_id: Option<i64> }

#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct GetJournalEntriesReq { pub account_id: Option<i64>, pub transaction_id: Option<String> }

#[derive(Debug, serde::Deserialize, serde::Serialize, schemars::JsonSchema)]
#[serde(rename_all(serialize = "camelCase"))]
pub struct JournalEntryLine {
    pub gl_account_id: i64,
    pub amount: f64,
}

#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct CreateJournalEntryReq { 
    pub office_id: i64, 
    pub date: String, 
    /// The currency of the entry as a 3-letter code, e.g. USD. Ask the user if unknown.
    pub currency_code: String,
    pub credits: Vec<JournalEntryLine>, 
    pub debits: Vec<JournalEntryLine>, 
    pub comment: Option<String> 
}

pub async fn list_gl_accounts(adapter: &FineractAdapter, req: ListGLAccountsReq) -> Result<CallToolResult, McpError> {
    let mut endpoint = "glaccounts".to_string();
    if let Some(t) = req.type_id { endpoint.push_str(&format!("?type={}", t)); }
    let res = adapter.execute_get(&endpoint, None).await.map_err(to_err)?;
    to_result(res)
}

pub async fn get_journal_entries(adapter: &FineractAdapter, req: GetJournalEntriesReq) -> Result<CallToolResult, McpError> {
    let mut endpoint = "journalentries".to_string();
    let mut params = Vec::new();
    if let Some(a) = req.account_id { params.push(format!("glAccountId={}", a)); }
    if let Some(t) = &req.transaction_id { params.push(format!("transactionId={}", t)); }
    if !params.is_empty() { endpoint.push_str(&format!("?{}", params.join("&"))); }
    let res = adapter.execute_get(&endpoint, None).await.map_err(to_err)?;
    to_result(res)
}

pub async fn create_journal_entry(adapter: &FineractAdapter, req: CreateJournalEntryReq) -> Result<CallToolResult, McpError> {
    let currency_code = req.currency_code.trim();
    if currency_code.is_empty() {
        return Err(McpError::invalid_params("currency_code is required, nothing was booked. Ask the user for the currency, e.g. USD.".to_string(), None));
    }
    let payload = json!({"officeId": req.office_id, "transactionDate": req.date, "currencyCode": currency_code, "comments": req.comment.unwrap_or_default(), "dateFormat": "dd MMMM yyyy", "locale": "en", "credits": req.credits, "debits": req.debits});
    let res = adapter.execute_post("journalentries", &payload).await.map_err(to_err)?;
    to_result(res)
}
