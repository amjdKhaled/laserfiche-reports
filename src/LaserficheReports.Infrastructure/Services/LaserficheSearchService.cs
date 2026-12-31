using System.Collections.Concurrent;
using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;
using LaserficheReports.Application.DTOs;
using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Common;
using LaserficheReports.Domain.Entities;
using LaserficheReports.Domain.Exceptions;
using LaserficheReports.Infrastructure.Adapters;
using Microsoft.Extensions.Logging;

namespace LaserficheReports.Infrastructure.Services;

/// <summary>
/// Implements Laserfiche search operations using Repository API server-side paging.
/// </summary>
internal sealed class LaserficheSearchService : ILaserficheSearchService
{
    private const int MaxPollDurationSeconds = 300;

    // SimpleSearches answers in about 0.1 s and holds nothing on the server. It returns at most 100 rows:
    // HTTP 200 means the rows are complete, 204 means none matched, and 206 means the list was cut at 100,
    // with @odata.count saying 100, not the real total (measured 2026-12-20).
    internal const int SimpleSearchRowLimit = 100;
    private static readonly TimeSpan SimpleSearchBudget = TimeSpan.FromSeconds(15);
    private static readonly TimeSpan PollInterval = TimeSpan.FromMilliseconds(500);

    private readonly IHttpClientFactory _httpClientFactory;
    private readonly IRepositoryContext _repositoryContext;
    private readonly ILaserficheApiAdapter _adapter;
    private readonly ISearchAuditLog _auditLog;
    private readonly ILogger<LaserficheSearchService> _logger;
    private readonly ILaserficheAuthService? _auth;
    private readonly IFullHierarchyPolicy? _hierarchy;

    // One gate per Laserfiche session; the service is scoped per request, the session is not.
    private static readonly ConcurrentDictionary<string, SemaphoreSlim> SessionSearches = new();

    public LaserficheSearchService(
        IHttpClientFactory httpClientFactory,
        IRepositoryContext repositoryContext,
        ILaserficheApiAdapter adapter,
        ISearchAuditLog auditLog,
        ILogger<LaserficheSearchService> logger,
        ILaserficheAuthService? auth = null, IFullHierarchyPolicy? hierarchy = null)
    {
        _httpClientFactory = httpClientFactory;
        _repositoryContext = repositoryContext;
        _adapter = adapter;
        _auditLog = auditLog;
        _logger = logger;
        _auth = auth;
        _hierarchy = hierarchy;
    }

    public Task<PagedResult<LFSearchResult>> QueryAsync(string expression, int page, int pageSize,
        string sort = "creationTime desc", string? field = null, bool readAll = false,
        CancellationToken cancellationToken = default, IReadOnlyList<string>? projectedFields = null)
    {
        if (sort is not ("creationTime desc" or "creationTime asc" or "lastModifiedTime desc" or "lastModifiedTime asc" or "name asc" or "name desc" or "id asc" or "id desc"))
            throw new ArgumentException("ترتيب البحث غير مدعوم.");
        return ExecuteSearchAsync("structured-query", SearchType.Advanced, expression,
            page, pageSize, cancellationToken, sort, field, readAll, projectedFields);
    }

    public Task<PagedResult<LFSearchResult>> SimpleSearchAsync(
        string query,
        int page,
        int pageSize,
        CancellationToken cancellationToken = default) =>
        ExecuteSearchAsync(
            query,
            SearchType.Simple,
            $"{{LF:Basic}}=\"{EscapeSearchTerm(query)}\"",
            page,
            pageSize,
            cancellationToken);

    public Task<PagedResult<LFSearchResult>> AdvancedSearchAsync(
        string searchExpression,
        int page,
        int pageSize,
        CancellationToken cancellationToken = default) =>
        ExecuteSearchAsync(
            searchExpression,
            SearchType.Advanced,
            searchExpression,
            page,
            pageSize,
            cancellationToken);

    public Task<PagedResult<LFSearchResult>> SearchByTemplateAsync(
        string templateName,
        int page,
        int pageSize,
        CancellationToken cancellationToken = default) =>
        ExecuteSearchAsync(
            templateName,
            SearchType.Advanced,
            $"{{[{EscapeSearchTerm(templateName)}]:[]}}",
            page,
            pageSize,
            cancellationToken);

    public Task<PagedResult<LFSearchResult>> SearchByFieldAsync(
        string fieldName,
        string fieldValue,
        int page,
        int pageSize,
        CancellationToken cancellationToken = default) =>
        ExecuteSearchAsync(
            $"{fieldName}={fieldValue}",
            SearchType.Advanced,
            $"{{[]:[{EscapeSearchTerm(fieldName)}]=\"{EscapeSearchTerm(fieldValue)}\"}}",
            page,
            pageSize,
            cancellationToken);

    private async Task<PagedResult<LFSearchResult>> ExecuteSearchAsync(
        string displayQuery,
        SearchType searchType,
        string expression,
        int page,
        int pageSize,
        CancellationToken cancellationToken, string sort = "creationTime desc",
        string? field = null, bool readAll = false, IReadOnlyList<string>? projectedFields = null)
    {
        using var budget = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        budget.CancelAfter(TimeSpan.FromSeconds(600));
        cancellationToken = budget.Token;
        ValidatePaging(page, pageSize);

        var repo = await _repositoryContext
            .GetActiveRepositoryAsync(cancellationToken)
            .ConfigureAwait(false);

        // One Laserfiche session runs one search at a time. The report button's search started while a
        // question's search was running in the same session: both failed, and so did every later search
        // in that session (2026-10-28). Searches of one session now wait their turn.
        var gate = SessionSearches.GetOrAdd(_auth?.SessionKey(repo) ?? repo.Key, static _ => new SemaphoreSlim(1, 1));
        var queueWatch = System.Diagnostics.Stopwatch.StartNew();
        await gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        if (queueWatch.ElapsedMilliseconds > 50)
            _logger.LogInformation("Stage=LF_SEARCH_QUEUE DurationMs={DurationMs}", queueWatch.ElapsedMilliseconds);
        try
        {
            if (_hierarchy == null)
                return await SearchInSessionAsync(repo, displayQuery, searchType, expression, page, pageSize,
                    cancellationToken, sort, field, readAll, projectedFields).ConfigureAwait(false);
            // The HTTP gateway removes denied candidates before they enter this service.
            // Read from zero through the last continuation; server offsets/counts are not authorized counts.
            var all = await SearchInSessionAsync(repo, displayQuery, searchType, expression, 1, pageSize,
                cancellationToken, sort, field, true, projectedFields).ConfigureAwait(false);
            if (!all.IsTotalCountExact || all.HasNextPage)
                throw new LaserficheException("تعذر إكمال التحقق من نتائج التقرير.", 503);
            return new PagedResult<LFSearchResult> {
                Items = readAll ? all.Items : all.Items.Skip(checked((page - 1) * pageSize)).Take(pageSize).ToArray(),
                TotalCount = all.Items.Count, IsTotalCountExact = true,
                HasMore = !readAll && (long)page * pageSize < all.Items.Count,
                PageNumber = page, PageSize = pageSize };
        }
        finally { gate.Release(); }
    }

    private async Task<PagedResult<LFSearchResult>> SearchInSessionAsync(
        RepositoryDescriptor repo,
        string displayQuery,
        SearchType searchType,
        string expression,
        int page,
        int pageSize,
        CancellationToken cancellationToken, string sort,
        string? field, bool readAll, IReadOnlyList<string>? projectedFields)
    {
        await _auditLog
            .RecordSearchAsync(repo.RepositoryId, displayQuery, cancellationToken)
            .ConfigureAwait(false);

        using var client = _httpClientFactory.CreateClient("LaserficheAuthenticated");

        // Every Laserfiche user can hold 16 open search operations, shared by all of that user's sessions,
        // and they stay open until closed: the 17th search failed with 9035 "too many existing operations"
        // until an administrator disconnected the sessions (measured 2026-12-20). A simple search holds
        // nothing, so it goes first; only a result larger than 100 rows runs a task-based search, and that
        // search is always closed after its rows are read.
        var complete = await TrySimpleSearchAsync(client, repo.RepositoryId, expression, page, pageSize,
            sort, field, readAll, projectedFields, cancellationToken).ConfigureAwait(false);
        if (complete is not null)
            return complete;

        var searchUrl = _adapter.BuildSearchUrl(repo.RepositoryId, SearchType.Advanced);
        var requestBody = new { searchCommand = expression };

        _logger.LogInformation(
            "Search submit → POST {Url} | query: {Query}",
            searchUrl,
            "validated-search");

        var submitWatch = System.Diagnostics.Stopwatch.StartNew();
        using var submitResponse = await client
            .PostAsJsonAsync(searchUrl, requestBody, JsonOptions.Default, cancellationToken)
            .ConfigureAwait(false);

        var submitBody = await submitResponse.Content
            .ReadAsStringAsync(cancellationToken)
            .ConfigureAwait(false);
        _logger.LogInformation("Stage=LF_SEARCH_START DurationMs={DurationMs} Status={Status}",
            submitWatch.ElapsedMilliseconds, (int)submitResponse.StatusCode);

        if (!submitResponse.IsSuccessStatusCode)
        {
            throw new LaserficheException(
                $"Search failed with HTTP {(int)submitResponse.StatusCode}. " +
                $"Query: {displayQuery}. Body: {submitBody}",
                (int)submitResponse.StatusCode);
        }

        using var submitDoc = JsonDocument.Parse(submitBody);
        if (submitDoc.RootElement.ValueKind == JsonValueKind.Object &&
            TryGetPropertyIgnoreCase(submitDoc.RootElement, "value", out var value) &&
            value.ValueKind == JsonValueKind.Array)
        {
            return await ReadRequestedPageAsync(client, submitBody, searchUrl, page, pageSize, cancellationToken, readAll: readAll)
                .ConfigureAwait(false);
        }

        var taskResult = JsonSerializer.Deserialize<LongOperationResponse>(submitBody, JsonOptions.Default)
            ?? throw new JsonException("Search submit response could not be deserialized.");

        if (string.IsNullOrWhiteSpace(taskResult.OperationToken) &&
            string.IsNullOrWhiteSpace(taskResult.TaskId) &&
            string.IsNullOrWhiteSpace(taskResult.Token))
        {
            throw new LaserficheException(
                $"Search for '{displayQuery}' returned neither an inline result collection nor an operation token. " +
                $"Body: {submitBody}",
                200);
        }

        var token = taskResult.OperationToken ?? taskResult.TaskId ?? taskResult.Token!;
        try
        {
            if (taskResult.Status?.Equals("Failed", StringComparison.OrdinalIgnoreCase) == true)
            {
                throw new LaserficheException(
                    $"Laserfiche search operation failed for query: {displayQuery}. " +
                    $"Errors: {string.Join("; ", taskResult.Errors)}",
                    500);
            }

            if (taskResult.Status?.Equals("Completed", StringComparison.OrdinalIgnoreCase) != true)
            {
                var waitWatch = System.Diagnostics.Stopwatch.StartNew();
                try { await WaitForSearchCompletionAsync(
                        client,
                        repo.RepositoryId,
                        token,
                        displayQuery,
                        cancellationToken)
                    .ConfigureAwait(false); }
                finally { _logger.LogInformation("Stage=LF_TASK_WAIT DurationMs={DurationMs}", waitWatch.ElapsedMilliseconds); }
            }

            return await FetchSearchResultsAsync(
                    client,
                    repo.RepositoryId,
                    token,
                    page,
                    pageSize,
                    cancellationToken, sort, field, readAll, projectedFields)
                .ConfigureAwait(false);
        }
        finally
        {
            // Also after a failure, a timeout or a cancelled request: an open search keeps its place.
            await CloseSearchAsync(client, repo.RepositoryId, token).ConfigureAwait(false);
        }
    }

    /// <summary>
    /// Runs the search as one SimpleSearches call. Returns the result when Laserfiche says the rows are
    /// complete (200 or 204); null when the list was cut (206), the call failed or took too long, so the
    /// caller runs the task-based search instead.
    /// </summary>
    private async Task<PagedResult<LFSearchResult>?> TrySimpleSearchAsync(
        HttpClient client, string repositoryId, string expression, int page, int pageSize,
        string sort, string? field, bool readAll, IReadOnlyList<string>? projectedFields,
        CancellationToken cancellationToken)
    {
        var url = AddSimpleSearchQuery(_adapter.BuildSearchUrl(repositoryId, SearchType.Simple), sort, field, projectedFields);
        var watch = System.Diagnostics.Stopwatch.StartNew();
        using var budget = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        budget.CancelAfter(SimpleSearchBudget);
        try
        {
            using var response = await client
                .PostAsJsonAsync(url, new { searchCommand = expression }, JsonOptions.Default, budget.Token)
                .ConfigureAwait(false);
            var status = (int)response.StatusCode;
            if (response.StatusCode == HttpStatusCode.NoContent)
            {
                _logger.LogInformation("Stage=LF_SIMPLE DurationMs={DurationMs} Status={Status} Rows=0 Complete=True",
                    watch.ElapsedMilliseconds, status);
                return CompleteResult([], page, pageSize, readAll);
            }

            var body = await response.Content.ReadAsStringAsync(budget.Token).ConfigureAwait(false);
            if (response.StatusCode != HttpStatusCode.OK)
            {
                _logger.LogInformation("Stage=LF_SIMPLE DurationMs={DurationMs} Status={Status} Complete=False",
                    watch.ElapsedMilliseconds, status);
                return null;
            }

            var parsed = ParseResultPage(body);
            // 200 is complete by Laserfiche's own answer; the checks below only guard against a server
            // that cut the list without saying so.
            var cut = parsed.NextLink is not null || parsed.Items.Count >= SimpleSearchRowLimit ||
                (parsed.TotalCount is int counted && counted > parsed.Items.Count);
            _logger.LogInformation("Stage=LF_SIMPLE DurationMs={DurationMs} Status={Status} Rows={Rows} Complete={Complete}",
                watch.ElapsedMilliseconds, status, parsed.Items.Count, !cut);
            return cut ? null : CompleteResult(parsed.Items.Select(MapSearchResult), page, pageSize, readAll);
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            _logger.LogWarning("Stage=LF_SIMPLE DurationMs={DurationMs} TimedOut=True Complete=False", watch.ElapsedMilliseconds);
            return null;
        }
        catch (Exception error) when (error is HttpRequestException or JsonException)
        {
            _logger.LogWarning("Stage=LF_SIMPLE DurationMs={DurationMs} Error={Error} Complete=False",
                watch.ElapsedMilliseconds, error.GetType().Name);
            return null;
        }
    }

    /// <summary>All rows of a search are in hand: the page, an exact total and whether more pages exist.</summary>
    internal static PagedResult<LFSearchResult> CompleteResult(
        IEnumerable<LFSearchResult> rows, int page, int pageSize, bool readAll)
    {
        var distinct = rows
            .GroupBy(r => r.EntryId)
            .Select(g => g
                .OrderByDescending(r => r.LastModifiedTime ?? r.CreationTime ?? DateTimeOffset.MinValue)
                .First())
            .ToList();
        var skip = checked((page - 1) * pageSize);
        var items = (readAll ? distinct : distinct.Skip(skip).Take(pageSize)).ToList().AsReadOnly();
        return new PagedResult<LFSearchResult>
        {
            Items = items,
            TotalCount = distinct.Count,
            IsTotalCountExact = true,
            HasMore = !readAll && skip + items.Count < distinct.Count,
            PageNumber = page,
            PageSize = pageSize
        };
    }

    /// <summary>
    /// Closes a task-based search so it stops holding one of the user's 16 search places. Best effort:
    /// the answer is already read, so a failed close is logged, never thrown.
    /// </summary>
    private async Task CloseSearchAsync(HttpClient client, string repositoryId, string operationToken)
    {
        var watch = System.Diagnostics.Stopwatch.StartNew();
        using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        try
        {
            using var response = await client
                .DeleteAsync(_adapter.BuildTaskStatusUrl(repositoryId, operationToken), limit.Token)
                .ConfigureAwait(false);
            if (response.IsSuccessStatusCode)
                _logger.LogInformation("Stage=LF_SEARCH_CLOSE DurationMs={DurationMs} Status={Status}",
                    watch.ElapsedMilliseconds, (int)response.StatusCode);
            else
                _logger.LogWarning("Stage=LF_SEARCH_CLOSE DurationMs={DurationMs} Status={Status} Closed=False",
                    watch.ElapsedMilliseconds, (int)response.StatusCode);
        }
        catch (Exception error) when (error is HttpRequestException or OperationCanceledException)
        {
            _logger.LogWarning("Stage=LF_SEARCH_CLOSE DurationMs={DurationMs} Error={Error} Closed=False",
                watch.ElapsedMilliseconds, error.GetType().Name);
        }
    }

    private static string AddSimpleSearchQuery(string url, string sort, string? field, IReadOnlyList<string>? projectedFields)
    {
        var projections = (projectedFields ?? []).Concat(field is null ? [] : new[] { field }).Distinct().ToArray();
        if (projections.Length > 10) throw new ArgumentException("Search supports up to ten projected fields.");
        var separator = url.Contains('?', StringComparison.Ordinal) ? '&' : '?';
        return $"{url}{separator}$count=true&$orderby={Uri.EscapeDataString(sort)}" +
            string.Concat(projections.Select(name => "&fields=" + Uri.EscapeDataString(name)));
    }

    private async Task WaitForSearchCompletionAsync(
        HttpClient client,
        string repositoryId,
        string operationToken,
        string displayQuery,
        CancellationToken cancellationToken)
    {
        var statusUrl = _adapter.BuildTaskStatusUrl(repositoryId, operationToken);
        var deadline = DateTimeOffset.UtcNow.AddSeconds(MaxPollDurationSeconds);

        while (DateTimeOffset.UtcNow < deadline)
        {
            await Task.Delay(PollInterval, cancellationToken).ConfigureAwait(false);

            using var statusResponse = await RepositoryDefinitionReader.GetAsync(client, statusUrl, _logger, cancellationToken).ConfigureAwait(false);
            var statusBody = await statusResponse.Content
                .ReadAsStringAsync(cancellationToken)
                .ConfigureAwait(false);

            if (!statusResponse.IsSuccessStatusCode)
            {
                throw new LaserficheException(
                    $"Search status endpoint returned HTTP {(int)statusResponse.StatusCode} for {statusUrl}. " +
                    $"Body: {statusBody}",
                    (int)statusResponse.StatusCode);
            }

            var status = ParseOperationStatus(statusBody);

            if (status.Status?.Equals("Completed", StringComparison.OrdinalIgnoreCase) == true)
                return;

            if (status.Status?.Equals("Failed", StringComparison.OrdinalIgnoreCase) == true)
            {
                throw new LaserficheException(
                    $"Laserfiche search operation failed for query: {displayQuery}. " +
                    $"Errors: {string.Join("; ", status.Errors)}",
                    500);
            }
        }

        throw new TimeoutException(
            $"Laserfiche search timed out after {MaxPollDurationSeconds} seconds. " +
            "Try a more specific query.");
    }

    private async Task<PagedResult<LFSearchResult>> FetchSearchResultsAsync(
        HttpClient client,
        string repositoryId,
        string operationToken,
        int page,
        int pageSize,
        CancellationToken cancellationToken, string sort, string? field, bool readAll, IReadOnlyList<string>? projectedFields)
    {
        var firstUrl = AddPagingQuery(
            _adapter.BuildSearchResultsUrl(repositoryId, operationToken), page, pageSize, sort, field, readAll, projectedFields);
        client.DefaultRequestHeaders.Remove("Prefer");
        // A complete read uses large pages: fewer page boundaries means fewer chances for rows with
        // equal sort keys (e.g. one bulk import) to move between pages while they are read.
        client.DefaultRequestHeaders.TryAddWithoutValidation("Prefer", $"odata.maxpagesize={(readAll ? CompleteReadPageSize : pageSize + 1)}");
        return await ReadRequestedPageAsync(client, null, firstUrl, 1, pageSize, cancellationToken, (page - 1) * pageSize, readAll)
            .ConfigureAwait(false);
    }

    internal const int CompleteReadPageSize = 1000;

    private async Task<PagedResult<LFSearchResult>> ReadRequestedPageAsync(
        HttpClient client, string? initialBody, string initialUrl, int page, int pageSize,
        CancellationToken cancellationToken, int serverSkip = 0, bool readAll = false)
    {
        var watch = System.Diagnostics.Stopwatch.StartNew();
        try
        {
            var result = await ReadRequestedPageCoreAsync(client, initialBody, initialUrl, page, pageSize,
                cancellationToken, serverSkip, readAll).ConfigureAwait(false);
            _logger.LogInformation("Stage=LF_RESULTS Rows={Rows} TotalCount={TotalCount} Exact={Exact} HasMore={HasMore}",
                result.Items.Count, result.TotalCount, result.IsTotalCountExact, result.HasNextPage);
            return result;
        }
        finally { _logger.LogInformation("Stage=LF_RESULTS DurationMs={DurationMs}", watch.ElapsedMilliseconds); }
    }

    private async Task<PagedResult<LFSearchResult>> ReadRequestedPageCoreAsync(
        HttpClient client,
        string? initialBody,
        string initialUrl,
        int page,
        int pageSize,
        CancellationToken cancellationToken, int serverSkip = 0, bool readAll = false)
    {
        var skip = checked((page - 1) * pageSize);
        var required = checked(skip + pageSize);
        var received = new List<LFSearchResult>(Math.Min(required, 512));
        var visitedUrls = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        string? nextUrl = initialUrl;
        string? body = initialBody;
        int? totalCount = null;

        while (!string.IsNullOrWhiteSpace(nextUrl))
        {
            cancellationToken.ThrowIfCancellationRequested();

            if (!visitedUrls.Add(nextUrl))
            {
                throw new LaserficheException(
                    $"Search-result pagination repeated a nextLink: {nextUrl}",
                    500);
            }

            if (body is null)
            {
                using var response = await RepositoryDefinitionReader.GetAsync(client, nextUrl, _logger, cancellationToken).ConfigureAwait(false);
                body = await response.Content.ReadAsStringAsync(cancellationToken).ConfigureAwait(false);

                if (!response.IsSuccessStatusCode)
                {
                    throw new LaserficheException(
                        $"Search results returned HTTP {(int)response.StatusCode} at {nextUrl}. Body: {body}",
                        (int)response.StatusCode);
                }
            }

            var parsed = ParseResultPage(body);
            received.AddRange(parsed.Items.Select(MapSearchResult));
            if (readAll && received.Count > 10000)
                throw new ArgumentException("نطاق التقرير كبير. حدد قالبًا أو مجلدًا أو شرطًا أضيق.");
            totalCount ??= parsed.TotalCount;
            nextUrl = ResolveNextLink(nextUrl, parsed.NextLink);
            body = null;

            _logger.LogInformation(
                "Search result chunk: {PageCount} item(s), buffered={Buffered}, total={Total}, pageServerCount={PageServerCount}, nextLink={HasNext}.",
                parsed.Items.Count, received.Count, totalCount, parsed.TotalCount, nextUrl is null ? "no" : "yes");

            if ((!readAll && received.Count >= required) || nextUrl is null)
                break;
        }

        var distinct = received
            .GroupBy(r => r.EntryId)
            .Select(g => g
                .OrderByDescending(r => r.LastModifiedTime ?? r.CreationTime ?? DateTimeOffset.MinValue)
                .First())
            .ToList();

        var items = (readAll ? distinct : distinct.Skip(skip).Take(pageSize)).ToList().AsReadOnly();
        // Laserfiche's @odata.count covers the delivered page only: 50 with $top=50 while 444 matched, and
        // 150 on each page of a complete read (2026-10-28). The total is known only once the rows end.
        var reachedEnd = nextUrl is null && (readAll || received.Count <= required);
        if (reachedEnd && totalCount is int counted && received.Count < counted)
        {
            _logger.LogWarning(
                "Stage=LF_RESULTS_MISMATCH ServerCount={ServerCount} RowsRead={RowsRead} DistinctEntries={Distinct} Pages={Pages}",
                counted, received.Count, distinct.Count, visitedUrls.Count);
            // The rows ended before the server's own count of its first page: rows are missing.
            if (readAll)
                throw new JsonException("The complete search rows do not match the server count.");
            reachedEnd = false;
        }
        if (received.Count != distinct.Count)
            _logger.LogInformation("Stage=LF_RESULTS_DUPLICATES RowsRead={RowsRead} DistinctEntries={Distinct}",
                received.Count, distinct.Count);
        return new PagedResult<LFSearchResult>
        {
            Items = items,
            // Exact once the rows ended; otherwise the rows seen so far, a lower bound. An empty page
            // past the first says nothing about how many rows the skipped pages held.
            TotalCount = serverSkip + distinct.Count,
            IsTotalCountExact = reachedEnd && (serverSkip == 0 || distinct.Count > 0),
            HasMore = !readAll && (!reachedEnd || skip + items.Count < distinct.Count),
            PageNumber = serverSkip > 0 ? serverSkip / pageSize + 1 : page,
            PageSize = pageSize
        };
    }

    private static ResultPage ParseResultPage(string body)
    {
        body = body.Trim();
        if (string.IsNullOrWhiteSpace(body))
            throw new JsonException("Search result response body was empty.");

        if (body.StartsWith('['))
        {
            var items = JsonSerializer.Deserialize<List<SearchResultResource>>(body, JsonOptions.Default) ?? [];
            return new ResultPage(items, null, items.Count);
        }

        using var document = JsonDocument.Parse(body);
        if (document.RootElement.ValueKind != JsonValueKind.Object ||
            !TryGetPropertyIgnoreCase(document.RootElement, "value", out var rows) || rows.ValueKind != JsonValueKind.Array)
            throw new JsonException("Search response did not contain a result array; cannot interpret it as zero matches.");

        var result = JsonSerializer.Deserialize<ODataPagedList<SearchResultResource>>(body, JsonOptions.Default)
            ?? throw new JsonException("Search result response could not be deserialized.");

        return new ResultPage(
            result.Value,
            result.NextLink ?? result.PlainNextLink,
            result.TotalCount ?? result.PlainCount ?? result.Count);
    }

    private static LongOperationResponse ParseOperationStatus(string body)
    {
        using var document = JsonDocument.Parse(body);
        var root = document.RootElement;
        if (root.ValueKind == JsonValueKind.Object &&
            TryGetPropertyIgnoreCase(root, "value", out var value) &&
            value.ValueKind == JsonValueKind.Array)
        {
            var first = value.EnumerateArray().FirstOrDefault();
            if (first.ValueKind == JsonValueKind.Undefined)
                throw new JsonException("Search status response contained no task.");
            return first.Deserialize<LongOperationResponse>(JsonOptions.Default)
                ?? throw new JsonException("Search status task could not be deserialized.");
        }

        return root.Deserialize<LongOperationResponse>(JsonOptions.Default)
            ?? throw new JsonException("Search status response could not be deserialized.");
    }

    private static LFSearchResult MapSearchResult(SearchResultResource r) => new()
    {
        EntryId = r.Id,
        PageCount = r.PageCount,
        Name = r.Name,
        FullPath = r.FullPath,
        EntryType = ParseEntryType(r.EntryType ?? r.ODataType),
        TemplateName = r.TemplateName,
        TemplateId = r.TemplateId,
        Creator = r.Creator,
        CreationTime = r.CreationTime,
        LastModifiedTime = r.LastModifiedTime,
        Fields = r.Fields.Select(f => new LFSearchField(f.Name, f.Values, f.HasMoreValues)).ToArray()
    };

    private static string? ResolveNextLink(string currentUrl, string? nextLink)
    {
        if (string.IsNullOrWhiteSpace(nextLink) ||
            !Uri.TryCreate(currentUrl, UriKind.Absolute, out var current))
            return null;

        if (!Uri.TryCreate(current, nextLink, out var resolved) ||
            (resolved.Scheme != Uri.UriSchemeHttp && resolved.Scheme != Uri.UriSchemeHttps) ||
            !string.Equals(resolved.Scheme, current.Scheme, StringComparison.OrdinalIgnoreCase) ||
            !string.Equals(resolved.Authority, current.Authority, StringComparison.OrdinalIgnoreCase))
        {
            throw new JsonException($"Search results nextLink points outside the active Laserfiche API host: {nextLink}");
        }

        return resolved.AbsoluteUri;
    }

    private static void ValidatePaging(int page, int pageSize)
    {
        if (page < 1 || page > 1_000_000)
            throw new ArgumentOutOfRangeException(nameof(page), "Page must be at least 1.");
        if (pageSize < 1 || pageSize > 200)
            throw new ArgumentOutOfRangeException(nameof(pageSize), "Page size must be at least 1.");
    }

    private static string AddPagingQuery(string url, int page, int pageSize, string sort, string? field, bool readAll, IReadOnlyList<string>? projectedFields)
    {
        var projections = (projectedFields ?? []).Concat(field is null ? [] : new[] { field }).Distinct().ToArray();
        if (projections.Length > 10) throw new ArgumentException("Search supports up to ten projected fields.");
        var skip = checked((page - 1) * pageSize);
        var separator = url.Contains('?', StringComparison.Ordinal) ? '&' : '?';
        return $"{url}{separator}$skip={skip}&$count=true&$orderby={Uri.EscapeDataString(sort)}" +
            // One row more than the page shows: that row, not @odata.count, tells whether more results exist.
            (readAll ? "" : $"&$top={pageSize + 1}") +
            string.Concat(projections.Select(name => "&fields=" + Uri.EscapeDataString(name)));
    }

    private static string EscapeSearchTerm(string term) =>
        term.Replace("\\", "\\\\").Replace("\"", "\\\"");

    private static LFEntryType ParseEntryType(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw))
            return LFEntryType.Unknown;

        var token = raw.TrimStart('#');
        var dot = token.LastIndexOf('.');
        if (dot >= 0)
            token = token[(dot + 1)..];

        return token.ToLowerInvariant() switch
        {
            "document" => LFEntryType.Document,
            "folder" => LFEntryType.Folder,
            "shortcut" => LFEntryType.Shortcut,
            "recordseries" => LFEntryType.RecordSeries,
            _ => LFEntryType.Unknown
        };
    }

    private static bool TryGetPropertyIgnoreCase(
        JsonElement element,
        string propertyName,
        out JsonElement value)
    {
        if (element.TryGetProperty(propertyName, out value))
            return true;

        foreach (var property in element.EnumerateObject())
        {
            if (string.Equals(property.Name, propertyName, StringComparison.OrdinalIgnoreCase))
            {
                value = property.Value;
                return true;
            }
        }

        value = default;
        return false;
    }

    private sealed record LongOperationResponse
    {
        [JsonPropertyName("operationToken")]
        public string? OperationToken { get; init; }

        [JsonPropertyName("taskId")]
        public string? TaskId { get; init; }

        [JsonPropertyName("token")]
        public string? Token { get; init; }

        [JsonPropertyName("status")]
        public string? Status { get; init; }

        [JsonPropertyName("percentComplete")]
        public int PercentComplete { get; init; }

        [JsonPropertyName("errors")]
        public List<JsonElement> Errors { get; init; } = [];
    }

    private sealed record ResultPage(List<SearchResultResource> Items, string? NextLink, int? TotalCount);

    private sealed record ODataPagedList<T>
    {
        [JsonPropertyName("value")]
        public List<T> Value { get; init; } = [];

        [JsonPropertyName("@odata.nextLink")]
        public string? NextLink { get; init; }

        [JsonPropertyName("nextLink")]
        public string? PlainNextLink { get; init; }

        [JsonPropertyName("@odata.count")]
        public int? TotalCount { get; init; }

        [JsonPropertyName("totalCount")]
        public int? PlainCount { get; init; }

        [JsonPropertyName("count")]
        public int? Count { get; init; }
    }

    private sealed record SearchFieldResource
    {
        public string Name { get; init; } = "";
        public List<string> Values { get; init; } = [];
        public bool HasMoreValues { get; init; }
    }

    private sealed record SearchResultResource
    {
        public List<SearchFieldResource> Fields { get; init; } = [];

        [JsonPropertyName("id")]
        public int Id { get; init; }

        [JsonPropertyName("name")]
        public string Name { get; init; } = string.Empty;

        [JsonPropertyName("fullPath")]
        public string FullPath { get; init; } = string.Empty;

        [JsonPropertyName("entryType")]
        public string? EntryType { get; init; }

        [JsonPropertyName("@odata.type")]
        public string? ODataType { get; init; }

        [JsonPropertyName("templateName")]
        public string? TemplateName { get; init; }

        [JsonPropertyName("templateId")]
        public int? TemplateId { get; init; }

        [JsonPropertyName("creator")]
        public string? Creator { get; init; }

        [JsonPropertyName("pageCount")]
        public int? PageCount { get; init; }

        [JsonPropertyName("creationTime")]
        public DateTimeOffset? CreationTime { get; init; }

        [JsonPropertyName("lastModifiedTime")]
        public DateTimeOffset? LastModifiedTime { get; init; }
    }
}
