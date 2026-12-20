using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Common;
using LaserficheReports.Domain.Entities;
using Microsoft.Extensions.Caching.Memory;

namespace LaserficheReports.Web;

/// <summary>
/// The values documents actually carry in the repository's List fields, and in the text fields the owner names
/// (Reports:ValueFields), for the planner and value grounding.
/// </summary>
/// <remarks>
/// A workflow fills «التصنيف الرئيسي للوثيقة*» from Dynamic Fields («وثائق الإسكان»، «الوثائق المحاسبية»), while the
/// template's own list holds test values («test 2»، «Ibrahem Three»): a question about «وثائق الإسكان» found no field
/// (2026-12-20, owner decision N9). Read with the signed-in user's token, so a user sees only values of documents they
/// may open; cached 30 minutes per repository and user. Ten fields per search, searches one after another (a shared
/// connection allows few open search operations), within a 20-second budget.
/// </remarks>
internal static class UsedFieldValues
{
    internal static readonly TimeSpan Lifetime = TimeSpan.FromMinutes(30);
    internal const int MaxValuesPerField = 100;

    internal sealed record Result(IReadOnlyDictionary<string, string[]> Values, string Status);

    internal static IReadOnlyList<string> FieldNames(IEnumerable<LFFieldDefinition> fields, IEnumerable<string> ownerFields)
    {
        var named = ownerFields.ToHashSet(StringComparer.Ordinal);
        // A name the search syntax cannot carry («[»، «"»، «\\») is left out instead of failing the whole read.
        return fields.Where(f => string.Equals(f.FieldType, "List", StringComparison.OrdinalIgnoreCase) || named.Contains(f.Name))
            .Select(f => f.Name).Where(name => !string.IsNullOrWhiteSpace(name) && name.Length <= 200 && !name.Any(char.IsControl) &&
                name.IndexOfAny(['"', '{', '}', '[', ']', '?', '\\']) < 0)
            .Distinct(StringComparer.Ordinal).ToArray();
    }

    internal static async Task<Result> ReadAsync(ILaserficheSearchService searches, IReadOnlyList<string> names,
        IMemoryCache? cache, string? cacheKey, CancellationToken ct)
    {
        if (names.Count == 0) return new(new Dictionary<string, string[]>(), "complete");
        var key = cacheKey is null ? null : "used-field-values:" + cacheKey + ":" + string.Join("|", names);
        if (key != null && cache != null && cache.TryGetValue(key, out Result? cached) && cached != null) return cached;

        using var budget = CancellationTokenSource.CreateLinkedTokenSource(ct);
        budget.CancelAfter(TimeSpan.FromSeconds(20));
        var counts = new Dictionary<string, Dictionary<string, int>>(StringComparer.Ordinal);
        var status = "complete";
        foreach (var chunk in names.Chunk(10))
        {
            var expression = LiveRepositoryReportService.Documents + " & (" +
                string.Join(" | ", chunk.Select(name => $"{{[]:[{LiveRepositoryReportService.Term(name, true)}]<>\"\"}}")) + ")";
            PagedResult<LFSearchResult> rows;
            try
            {
                rows = await searches.QueryAsync(expression, 1, 200, "id desc", readAll: true,
                    cancellationToken: budget.Token, projectedFields: chunk);
            }
            catch (ArgumentException)
            {
                // Over 10,000 matching documents: the 200 newest stand for the rest.
                rows = await searches.QueryAsync(expression, 1, 200, "id desc", cancellationToken: budget.Token, projectedFields: chunk);
                status = "partial";
            }
            foreach (var field in rows.Items.SelectMany(item => item.Fields))
            {
                if (!chunk.Contains(field.Name, StringComparer.Ordinal)) continue;
                var perField = counts.TryGetValue(field.Name, out var known) ? known : counts[field.Name] = new(StringComparer.Ordinal);
                foreach (var value in field.Values.Where(v => !string.IsNullOrWhiteSpace(v)).Select(v => v.Trim()))
                    perField[value] = perField.GetValueOrDefault(value) + 1;
                if (field.HasMoreValues) status = "partial";
            }
        }
        var result = new Result(counts.ToDictionary(pair => pair.Key, pair => pair.Value
            .OrderByDescending(v => v.Value).ThenBy(v => v.Key, StringComparer.Ordinal).Take(MaxValuesPerField)
            .Select(v => v.Key[..Math.Min(80, v.Key.Length)]).ToArray(), StringComparer.Ordinal), status);
        if (key != null && cache != null) cache.Set(key, result, Lifetime);
        return result;
    }
}
