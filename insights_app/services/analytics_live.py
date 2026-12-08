import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import seaborn as sns
from wordcloud import WordCloud

try:
    from sklearn.compose import ColumnTransformer
    from sklearn.impute import SimpleImputer
    from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
    from sklearn.model_selection import train_test_split
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder
    from xgboost import XGBRegressor
except Exception:  # Optional until the real-data environment is installed.
    ColumnTransformer = None


LIVE_CHART_FILES = {
    'interaction_bar': 'interaction_bar.png',
    'interaction_pie': 'interaction_pie.png',
    'likes_vs_reach': 'likes_vs_reach.png',
    'comments_vs_reach': 'comments_vs_reach.png',
    'saves_vs_reach': 'saves_vs_reach.png',
    'shares_vs_reach': 'shares_vs_reach.png',
    'top20_hashtags': 'top20_hashtags.png',
    'correlation_matrix': 'correlation_matrix.png',
    'reach_by_post_type': 'reach_by_post_type.png',
    'reach_trend': 'reach_trend.png',
    'engagement_over_time': 'engagement_over_time.png',
    'caption_wc': 'caption_wc.png',
    'hashtag_wc': 'hashtag_wc.png',
    'bestday': 'bestday.jpg',
    'besthour': 'besthour.jpg',
    'avgreachbydayandhour': 'avgreachbydayandhour.jpg',
    'avgreachbycaptionlength': 'avgreachbycaptionlength.jpg',
    'besthashtagcount': 'besthashtagcount.jpg',
    'bestmediatype': 'bestmediatype.jpg',
    'profile_vs_follows': 'profile_vs_follows.png',
    'top_post_formats': 'top_post_formats.png',
    'hashtag_engagement': 'hashtag_engagement.png',
    'followers_growth': 'followers_growth.png',
    'model_feature_importance': 'model_feature_importance.png',
    'actual_vs_predicted': 'actual_vs_predicted.png',
}

MODEL_FEATURE_FILES = ['model_feature_importance.png', 'actual_vs_predicted.png']
BEST_TIME_FILES = ['bestday.jpg', 'besthour.jpg', 'avgreachbydayandhour.jpg', 'avgreachbycaptionlength.jpg']
HASHTAG_CAPTION_FILES = ['besthashtagcount.jpg', 'caption_wc.png', 'hashtag_wc.png']
MEDIA_TYPE_FILES = ['bestmediatype.jpg']


def _num(series):
    return pd.to_numeric(series, errors='coerce').fillna(0)


def _reach_column(df):
    for candidate in ('Reach', 'Views', 'Impressions'):
        if candidate in df.columns:
            values = pd.to_numeric(df[candidate], errors='coerce').fillna(0)
            if values.abs().sum() > 0:
                return candidate
    return None


def _safe_filename(value):
    return re.sub(r'[^A-Za-z0-9_.-]+', '_', str(value))


def _apply_calm_creator_chart_theme():
    """Apply Palette A (Calm Creator) styling to generated matplotlib/seaborn figures."""
    plt.rcParams.update({
        'figure.facecolor': '#FFFFFF',
        'axes.facecolor': '#FFFFFF',
        'axes.edgecolor': '#E7E5DF',
        'axes.labelcolor': '#252A34',
        'axes.titlecolor': '#252A34',
        'axes.titlesize': 12,
        'axes.titleweight': 'bold',
        'axes.spines.top': False,
        'axes.spines.right': False,
        'axes.grid': True,
        'axes.axisbelow': True,
        'grid.color': '#E7E5DF',
        'grid.alpha': 0.7,
        'grid.linestyle': '--',
        'text.color': '#252A34',
        'xtick.color': '#5F6773',
        'ytick.color': '#5F6773',
        'axes.prop_cycle': plt.cycler(color=['#5D9C91', '#A99ACB', '#A8BFA8', '#D6B66B', '#E89A86']),
    })


def _savefig(output_dir: Path, filename: str):
    path = output_dir / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    plt.tight_layout()
    plt.savefig(path, dpi=140, bbox_inches='tight', facecolor='#FFFFFF')
    plt.close()
    return path


def _blank_chart(output_dir, filename, title, message='No data available'):
    plt.figure(figsize=(9, 5))
    plt.text(0.5, 0.5, message, ha='center', va='center', fontsize=14)
    plt.title(title)
    plt.axis('off')
    return _savefig(output_dir, filename)


def enrich_dataframe(df):
    df = df.copy()
    if 'Date' in df.columns:
        # Instagram timestamps are UTC. Convert to the configured reporting
        # timezone before deriving weekday/hour so recommendations match the
        # account owner's local posting time.
        from django.conf import settings
        analytics_tz = getattr(settings, 'INSTAGRAM_ANALYTICS_TIME_ZONE', 'Asia/Kolkata')
        parsed_dates = pd.to_datetime(df['Date'], errors='coerce', utc=True)
        df['Date'] = parsed_dates.dt.tz_convert(analytics_tz)
        df['Day'] = df['Date'].dt.day_name().fillna('Unknown')
        df['Hour'] = df['Date'].dt.hour.fillna(-1).astype(int)
    else:
        df['Date'] = pd.NaT
        df['Day'] = 'Unknown'
        df['Hour'] = -1

    source_reach_col = _reach_column(df)
    for col in ['Likes', 'Comments', 'Shares', 'Saves', 'Views', 'Reach', 'Impressions', 'Total Interactions']:
        if col in df.columns:
            df[col] = _num(df[col])
        else:
            df[col] = 0

    if 'Caption' not in df.columns:
        df['Caption'] = ''
    df['Caption'] = df['Caption'].fillna('').astype(str)
    df['Caption Length'] = df['Caption'].str.len()

    if 'Hashtags' not in df.columns:
        df['Hashtags'] = df['Caption'].str.findall(r'(?i)#([A-Za-z0-9_]+)').apply(lambda xs: ' '.join(f'#{x}' for x in xs))
    else:
        df['Hashtags'] = df['Hashtags'].fillna('').astype(str)
    df['Hashtag Count'] = df['Hashtags'].str.findall(r'#\w+').str.len()

    if 'Media Type' not in df.columns:
        df['Media Type'] = 'Unknown'
    df['Media Type'] = df['Media Type'].fillna('Unknown').astype(str).replace('', 'Unknown')

    if 'Media Product Type' not in df.columns:
        df['Media Product Type'] = df['Media Type']

    df['Primary Reach'] = _num(df[source_reach_col]) if source_reach_col else 0
    df['Engagement'] = df[['Likes', 'Comments', 'Shares', 'Saves']].sum(axis=1)
    return df


def _safe_wordcloud(text, output_dir, filename, title):
    words = ' '.join(str(text).split()).strip()
    if not words:
        return _blank_chart(output_dir, filename, title)
    try:
        wc = WordCloud(width=1200, height=600, background_color='white', collocations=False).generate(words)
        plt.figure(figsize=(12, 6))
        plt.imshow(wc, interpolation='bilinear')
        plt.axis('off')
        plt.title(title)
        return _savefig(output_dir, filename)
    except Exception:
        return _blank_chart(output_dir, filename, title)


def _plot_model(df, output_dir):
    if ColumnTransformer is None or len(df) < 30 or df['Primary Reach'].nunique() < 5:
        return None, {
            'available': False,
            'reason': 'Not enough usable history for a reliable personalized XGBoost model (minimum 30 posts with at least 5 distinct reach values).',
        }

    features = ['Hour', 'Caption Length', 'Hashtag Count', 'Likes', 'Comments', 'Shares', 'Saves', 'Media Type']
    x = df[features].copy()
    y = df['Primary Reach'].astype(float)

    numeric_features = ['Hour', 'Caption Length', 'Hashtag Count', 'Likes', 'Comments', 'Shares', 'Saves']
    categorical_features = ['Media Type']
    preprocessor = ColumnTransformer(
        transformers=[
            ('num', SimpleImputer(strategy='median'), numeric_features),
            ('cat', Pipeline([
                ('imputer', SimpleImputer(strategy='most_frequent')),
                ('onehot', OneHotEncoder(handle_unknown='ignore')),
            ]), categorical_features),
        ]
    )

    model = XGBRegressor(
        n_estimators=220,
        max_depth=4,
        learning_rate=0.05,
        subsample=0.9,
        colsample_bytree=0.9,
        objective='reg:squarederror',
        random_state=42,
        n_jobs=2,
    )
    pipeline = Pipeline([('prep', preprocessor), ('model', model)])

    x_train, x_test, y_train, y_test = train_test_split(x, y, test_size=0.2, random_state=42)
    pipeline.fit(x_train, y_train)
    predictions = pipeline.predict(x_test)

    plt.figure(figsize=(7, 6))
    plt.scatter(y_test, predictions, alpha=0.85, color='#5D9C91', edgecolors='#FFFFFF', linewidth=0.6)
    lower = float(min(y_test.min(), predictions.min()))
    upper = float(max(y_test.max(), predictions.max()))
    plt.plot([lower, upper], [lower, upper], linestyle='--', color='#A99ACB', linewidth=2)
    plt.title('Actual vs Predicted Reach (held-out posts)')
    plt.xlabel('Actual Reach')
    plt.ylabel('Predicted Reach')
    _savefig(output_dir, 'actual_vs_predicted.png')

    rmse = math.sqrt(mean_squared_error(y_test, predictions))
    metrics = {
        'available': True,
        'MAE': float(mean_absolute_error(y_test, predictions)),
        'RMSE': float(rmse),
        'R2': float(r2_score(y_test, predictions)) if len(y_test) > 1 else 0.0,
        'test_rows': int(len(y_test)),
        'train_rows': int(len(y_train)),
    }

    transformed_names = list(pipeline.named_steps['prep'].get_feature_names_out())
    importances = pipeline.named_steps['model'].feature_importances_
    importance_df = pd.DataFrame({'feature': transformed_names, 'importance': importances}).sort_values('importance', ascending=False).head(15)

    plt.figure(figsize=(10, 7))
    plt.barh(importance_df['feature'][::-1], importance_df['importance'][::-1])
    plt.title('XGBoost Feature Importance')
    plt.xlabel('Importance')
    _savefig(output_dir, 'model_feature_importance.png')
    return 'model_feature_importance.png', metrics


def _rank_posting_windows(time_df, column, top_n=3):
    """Return the strongest posting windows with sample counts and caveats."""
    if time_df.empty or column not in time_df:
        return []
    stats = (time_df.groupby(column)['Primary Reach']
             .agg(avg_reach='mean', posts='count')
             .reset_index())
    stats = stats[stats[column].notna()].copy()
    if stats.empty:
        return []
    # Prefer windows backed by at least two posts. If none meet that threshold,
    # still show the observed leaders but mark them as limited evidence.
    reliable = stats[stats['posts'] >= 2]
    pool = reliable if not reliable.empty else stats
    pool = pool.sort_values(['avg_reach', 'posts'], ascending=[False, False]).head(top_n)
    results = []
    for _, row in pool.iterrows():
        value = row[column]
        label = f'{int(value):02d}:00–{(int(value) + 1) % 24:02d}:00' if column == 'Hour' else str(value)
        results.append({
            'label': label,
            'avg_reach': round(float(row['avg_reach']), 1),
            'posts': int(row['posts']),
            'limited_sample': int(row['posts']) < 2,
        })
    return results


def _chart_data(df, account_df=None):
    reach_label = _reach_column(df) or 'Primary Reach'
    total_posts = int(len(df))
    total_reach = float(df['Primary Reach'].sum())
    total_views = float(df['Views'].sum())

    summary = {
        'total_posts': total_posts,
        'total_reach': int(total_reach),
        'total_views': int(total_views),
        'total_likes': int(df['Likes'].sum()),
        'total_comments': int(df['Comments'].sum()),
        'total_shares': int(df['Shares'].sum()),
        'total_saves': int(df['Saves'].sum()),
        'avg_reach': round(float(df['Primary Reach'].mean()), 2) if total_posts else 0,
        'avg_views': round(float(df['Views'].mean()), 2) if total_posts else 0,
        'avg_engagement': round(float(df['Engagement'].mean()), 2) if total_posts else 0,
        'reach_label': reach_label,
    }

    if account_df is not None and not account_df.empty and 'Metric' in account_df.columns:
        account_df = account_df.copy()
        account_df['Value'] = _num(account_df.get('Value', 0))
        if 'End Time' in account_df.columns:
            account_df['End Time'] = pd.to_datetime(account_df['End Time'], errors='coerce', utc=True)
            account_df = account_df.sort_values('End Time')
        for metric, key in [
            ('reach', 'account_latest_reach'),
            ('views', 'account_latest_views'),
            ('accounts_engaged', 'accounts_engaged'),
            ('total_interactions', 'account_latest_interactions'),
            ('follows_and_unfollows', 'follows_and_unfollows'),
            ('profile_links_taps', 'profile_links_taps'),
        ]:
            subset = account_df[account_df['Metric'].astype(str).str.lower() == metric]
            if not subset.empty:
                if metric in {'follows_and_unfollows', 'profile_links_taps'}:
                    summary[key] = int(subset['Value'].sum())
                else:
                    summary[key] = int(subset.iloc[-1]['Value'])
    return summary


def generate_live_analytics(df, output_dir, account_df=None):
    _apply_calm_creator_chart_theme()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    df = enrich_dataframe(df)
    account_df = account_df if account_df is not None else pd.DataFrame()

    # A connected account can legitimately return zero media items (for example,
    # a new account or when the media endpoint has no eligible items). Pandas
    # bar/pie plotting on an empty Series can raise IndexError, which used to
    # abort the OAuth callback after Meta authorization had already succeeded.
    # Produce the complete chart set as blank/placeholder charts instead and
    # let the dashboard report that no media data is currently available.
    if df.empty:
        for filename, title in [
            ('interaction_bar.png', 'Interaction Distribution'),
            ('interaction_pie.png', 'Interaction Distribution'),
            ('likes_vs_reach.png', 'Likes vs Reach'),
            ('comments_vs_reach.png', 'Comments vs Reach'),
            ('saves_vs_reach.png', 'Saves vs Reach'),
            ('shares_vs_reach.png', 'Shares vs Reach'),
            ('top20_hashtags.png', 'Top 20 Hashtags'),
            ('correlation_matrix.png', 'Correlation Matrix'),
            ('reach_by_post_type.png', 'Average Reach by Media Type'),
            ('reach_trend.png', 'Reach Trend'),
            ('engagement_over_time.png', 'Engagement Over Time'),
            ('caption_wc.png', 'Caption Wordcloud'),
            ('hashtag_wc.png', 'Hashtag Wordcloud'),
            ('bestday.jpg', 'Average Reach by Day'),
            ('besthour.jpg', 'Average Reach by Hour'),
            ('avgreachbydayandhour.jpg', 'Average Reach by Day and Hour'),
            ('avgreachbycaptionlength.jpg', 'Average Reach by Caption Length'),
            ('besthashtagcount.jpg', 'Average Reach by Hashtag Count'),
            ('bestmediatype.jpg', 'Average Reach by Media Type'),
            ('profile_vs_follows.png', 'Profile Activity'),
            ('top_post_formats.png', 'Top Post Formats'),
            ('hashtag_engagement.png', 'Hashtag Engagement'),
            ('followers_growth.png', 'Follower Growth'),
            ('model_feature_importance.png', 'XGBoost Feature Importance'),
            ('actual_vs_predicted.png', 'Actual vs Predicted Reach'),
        ]:
            _blank_chart(output_dir, filename, title)

        summary = _chart_data(df, account_df)
        model_metrics = {
            'available': False,
            'reason': 'No eligible Instagram media items are available for media analytics yet.',
        }
        insights = ['No real Instagram media is available in the current cache yet.']
        analytics_payload = {
            'generated_at': pd.Timestamp.utcnow().isoformat(),
            'metrics': summary,
            'model_metrics': model_metrics,
            'insights': insights,
            'best_days': [],
            'best_hours': [],
            'analytics_timezone': getattr(__import__('django.conf', fromlist=['settings']).settings, 'INSTAGRAM_ANALYTICS_TIME_ZONE', 'Asia/Kolkata'),
            'chart_files': LIVE_CHART_FILES,
            'model_feature_files': MODEL_FEATURE_FILES,
            'best_time_files': BEST_TIME_FILES,
            'hashtag_caption_files': HASHTAG_CAPTION_FILES,
            'media_type_files': MEDIA_TYPE_FILES,
        }
        (output_dir / 'analytics.json').write_text(
            json.dumps(analytics_payload, indent=2), encoding='utf-8'
        )
        return analytics_payload

    # Core interactions.
    interactions = df[['Likes', 'Comments', 'Shares', 'Saves']].sum()
    plt.figure(figsize=(8, 5))
    interactions.plot(kind='bar')
    plt.title('Interaction Distribution')
    plt.ylabel('Count')
    _savefig(output_dir, 'interaction_bar.png')

    plt.figure(figsize=(7, 7))
    if interactions.sum() > 0:
        interactions.plot(kind='pie', autopct='%1.1f%%', colors=['#5D9C91', '#A99ACB', '#A8BFA8', '#D6B66B'])
        plt.ylabel('')
    else:
        plt.text(0.5, 0.5, 'No interaction data', ha='center', va='center')
        plt.axis('off')
    plt.title('Interaction Distribution')
    _savefig(output_dir, 'interaction_pie.png')

    relationship_specs = [
        ('Likes', 'likes_vs_reach.png', 'Likes vs Reach'),
        ('Comments', 'comments_vs_reach.png', 'Comments vs Reach'),
        ('Saves', 'saves_vs_reach.png', 'Saves vs Reach'),
        ('Shares', 'shares_vs_reach.png', 'Shares vs Reach'),
    ]
    for x_col, filename, title in relationship_specs:
        plt.figure(figsize=(8, 6))
        sns.scatterplot(data=df, x=x_col, y='Primary Reach')
        plt.title(title)
        plt.xlabel(x_col)
        plt.ylabel('Reach / Views fallback')
        _savefig(output_dir, filename)

    # Time charts.
    time_df = df.dropna(subset=['Date']).copy()
    if not time_df.empty:
        trend = time_df.groupby(time_df['Date'].dt.date)['Primary Reach'].sum()
        plt.figure(figsize=(10, 5))
        trend.plot()
        plt.title('Reach Trend')
        plt.ylabel('Reach')
        _savefig(output_dir, 'reach_trend.png')

        eng = time_df.groupby(time_df['Date'].dt.date)['Engagement'].sum()
        plt.figure(figsize=(10, 5))
        eng.plot()
        plt.title('Engagement Over Time')
        plt.ylabel('Interactions')
        _savefig(output_dir, 'engagement_over_time.png')

        day_order = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
        day_stats = time_df.groupby('Day')['Primary Reach'].agg(['mean', 'count']).reindex(day_order).dropna()
        plt.figure(figsize=(10, 5))
        ax = day_stats['mean'].plot(kind='bar')
        ax.set_xticklabels([f'{day} (n={int(day_stats.loc[day, "count"])})' for day in day_stats.index], rotation=25, ha='right')
        plt.title('Average Reach by Day (post count shown)')
        plt.ylabel('Average Reach')
        _savefig(output_dir, 'bestday.jpg')

        hour_stats = time_df.groupby('Hour')['Primary Reach'].agg(['mean', 'count']).dropna().sort_index()
        plt.figure(figsize=(11, 5))
        ax = hour_stats['mean'].plot(kind='bar')
        ax.set_xticklabels([f'{int(hour):02d}:00 (n={int(hour_stats.loc[hour, "count"])})' for hour in hour_stats.index], rotation=35, ha='right')
        plt.title('Average Reach by Hour (post count shown)')
        plt.ylabel('Average Reach')
        _savefig(output_dir, 'besthour.jpg')

        pivot = time_df.pivot_table(index='Day', columns='Hour', values='Primary Reach', aggfunc='mean').reindex(day_order)
        plt.figure(figsize=(12, 6))
        sns.heatmap(pivot, annot=False, cmap=sns.light_palette('#5D9C91', as_cmap=True))
        plt.title('Average Reach by Day and Hour')
        _savefig(output_dir, 'avgreachbydayandhour.jpg')

    else:
        for filename, title in [('reach_trend.png', 'Reach Trend'), ('engagement_over_time.png', 'Engagement Over Time'), ('bestday.jpg', 'Average Reach by Day'), ('besthour.jpg', 'Average Reach by Hour'), ('avgreachbydayandhour.jpg', 'Average Reach by Day and Hour')]:
            _blank_chart(output_dir, filename, title)

    # Caption / hashtag analysis.
    bins = pd.cut(df['Caption Length'], bins=[-1, 50, 100, 200, 500, float('inf')], labels=['0-50', '51-100', '101-200', '201-500', '500+'])
    caption_perf = df.assign(Caption_Bucket=bins).groupby('Caption_Bucket', observed=False)['Primary Reach'].mean().dropna()
    if not caption_perf.empty:
        plt.figure(figsize=(9, 5))
        caption_perf.plot(kind='bar')
        plt.title('Average Reach by Caption Length')
        plt.ylabel('Average Reach')
        _savefig(output_dir, 'avgreachbycaptionlength.jpg')
    else:
        _blank_chart(output_dir, 'avgreachbycaptionlength.jpg', 'Average Reach by Caption Length')

    hashtag_perf = df.groupby('Hashtag Count')['Primary Reach'].mean().sort_values(ascending=False).head(10)
    if not hashtag_perf.empty:
        plt.figure(figsize=(9, 5))
        hashtag_perf.sort_index().plot(kind='bar')
        plt.title('Average Reach by Hashtag Count')
        plt.ylabel('Average Reach')
        _savefig(output_dir, 'besthashtagcount.jpg')
    else:
        _blank_chart(output_dir, 'besthashtagcount.jpg', 'Average Reach by Hashtag Count')

    _safe_wordcloud(df['Caption'], output_dir, 'caption_wc.png', 'Caption Wordcloud')
    _safe_wordcloud(df['Hashtags'], output_dir, 'hashtag_wc.png', 'Hashtag Wordcloud')

    hashtag_rows = []
    for _, row in df.iterrows():
        for tag in re.findall(r'#\w+', str(row['Hashtags'])):
            hashtag_rows.append((tag.lower(), row['Primary Reach'], row['Engagement']))
    if hashtag_rows:
        hashtags_df = pd.DataFrame(hashtag_rows, columns=['Hashtag', 'Reach', 'Engagement'])
        top_hashtags = hashtags_df.groupby('Hashtag').agg(Posts=('Hashtag', 'size'), AvgReach=('Reach', 'mean'), AvgEngagement=('Engagement', 'mean')).sort_values('Posts', ascending=False).head(20)
        plt.figure(figsize=(11, 7))
        top_hashtags['Posts'].sort_values().plot(kind='barh')
        plt.title('Top 20 Hashtags by Usage')
        plt.xlabel('Posts')
        _savefig(output_dir, 'top20_hashtags.png')

        plt.figure(figsize=(11, 7))
        top_hashtags['AvgEngagement'].sort_values().plot(kind='barh')
        plt.title('Hashtag Engagement')
        plt.xlabel('Average Engagement')
        _savefig(output_dir, 'hashtag_engagement.png')
    else:
        _blank_chart(output_dir, 'top20_hashtags.png', 'Top 20 Hashtags')
        _blank_chart(output_dir, 'hashtag_engagement.png', 'Hashtag Engagement')

    # Media type.
    media_perf = df.groupby('Media Type')['Primary Reach'].mean().sort_values(ascending=False)
    if not media_perf.empty:
        plt.figure(figsize=(9, 5))
        media_perf.sort_values().plot(kind='barh')
        plt.title('Average Reach by Media Type')
        plt.xlabel('Average Reach')
        _savefig(output_dir, 'bestmediatype.jpg')
        _savefig(output_dir, 'reach_by_post_type.png')
    else:
        _blank_chart(output_dir, 'bestmediatype.jpg', 'Average Reach by Media Type')
        _blank_chart(output_dir, 'reach_by_post_type.png', 'Average Reach by Media Type')

    type_counts = df['Media Type'].value_counts()
    if not type_counts.empty:
        plt.figure(figsize=(9, 5))
        type_counts.plot(kind='bar')
        plt.title('Top Post Formats')
        plt.ylabel('Post Count')
        _savefig(output_dir, 'top_post_formats.png')
    else:
        _blank_chart(output_dir, 'top_post_formats.png', 'Top Post Formats')

    # Correlation and profile/follows placeholder from account insights where available.
    numeric_cols = ['Primary Reach', 'Views', 'Likes', 'Comments', 'Shares', 'Saves', 'Engagement', 'Caption Length', 'Hashtag Count']
    corr = df[numeric_cols].corr()
    plt.figure(figsize=(10, 8))
    sns.heatmap(corr, annot=True, fmt='.2f', cmap=sns.diverging_palette(15, 172, as_cmap=True), center=0)
    plt.title('Correlation Matrix')
    _savefig(output_dir, 'correlation_matrix.png')

    account_summary = _chart_data(df, account_df)
    profile_values = []
    profile_labels = []
    if 'profile_links_taps' in account_summary:
        profile_labels.append('Profile link/contact taps')
        profile_values.append(account_summary['profile_links_taps'])
    if 'follows_and_unfollows' in account_summary:
        profile_labels.append('Follows / unfollows')
        profile_values.append(account_summary['follows_and_unfollows'])
    if profile_values:
        plt.figure(figsize=(8, 5))
        plt.bar(profile_labels, profile_values)
        plt.title('Profile Activity (available account metrics)')
        plt.ylabel('Interactions')
        plt.xticks(rotation=12, ha='right')
        _savefig(output_dir, 'profile_vs_follows.png')
    else:
        _blank_chart(output_dir, 'profile_vs_follows.png', 'Profile Activity', 'Meta did not return profile link taps or follow activity for this account and date range. Check sync diagnostics and account eligibility.')

    if not account_df.empty and 'Metric' in account_df.columns:
        follow_df = account_df[account_df['Metric'].astype(str).str.lower() == 'follows_and_unfollows'].copy()
        if not follow_df.empty:
            follow_df['Value'] = _num(follow_df['Value'])
            if 'End Time' in follow_df.columns:
                follow_df['End Time'] = pd.to_datetime(follow_df['End Time'], errors='coerce', utc=True)
                dated = follow_df.dropna(subset=['End Time']).sort_values('End Time')
            else:
                dated = pd.DataFrame()
            plt.figure(figsize=(10, 5))
            if not dated.empty:
                dated = dated.groupby('End Time', as_index=False)['Value'].sum()
                dated.plot(x='End Time', y='Value', ax=plt.gca(), legend=False, marker='o')
                plt.title('Daily Follows / Unfollows')
                plt.ylabel('Account changes')
            else:
                # A period total is useful, but is not a daily growth series.
                totals = follow_df['Value'].sum()
                plt.bar(['Selected period total'], [totals])
                plt.title('Follower Activity (period total; daily history not returned)')
                plt.ylabel('Follows / unfollows reported')
            _savefig(output_dir, 'followers_growth.png')
        else:
            _blank_chart(output_dir, 'followers_growth.png', 'Follower Growth', 'Meta did not return follows_and_unfollows for this account and date range. This metric may be unavailable for accounts below Meta eligibility thresholds.')
    else:
        _blank_chart(output_dir, 'followers_growth.png', 'Follower Growth', 'Account-level follower history was not returned by Meta.')

    # ML model.
    model_chart, model_metrics = _plot_model(df, output_dir)
    if model_chart is None:
        _blank_chart(output_dir, 'model_feature_importance.png', 'XGBoost Feature Importance', model_metrics.get('reason', 'Model unavailable'))
        _blank_chart(output_dir, 'actual_vs_predicted.png', 'Actual vs Predicted Reach', model_metrics.get('reason', 'Model unavailable'))

    summary = _chart_data(df, account_df)
    best_days = _rank_posting_windows(time_df, 'Day')
    best_hours = _rank_posting_windows(time_df, 'Hour')

    insights = []
    if not df.empty:
        if not time_df.empty:
            if best_days:
                insights.append('📅 Strongest observed posting days: ' + ', '.join(item['label'] for item in best_days) + '.')
            if best_hours:
                insights.append('⏰ Strongest observed posting hours: ' + ', '.join(item['label'] for item in best_hours) + '.')
        best_type = df.groupby('Media Type')['Primary Reach'].mean().idxmax()
        insights.append(f'🎥 {best_type} currently has the highest average reach among the available media types.')
        if df['Hashtag Count'].notna().any():
            best_tag_count = int(df.groupby('Hashtag Count')['Primary Reach'].mean().idxmax())
            insights.append(f'🔖 Posts with about {best_tag_count} hashtags currently have the highest average reach.')
        top_post = df.loc[df['Primary Reach'].idxmax()]
        insights.append(f'🚀 Highest-reach post recorded: {int(top_post["Primary Reach"]):,}.')
        insights.append(f'💾 Average engagement per post is {summary["avg_engagement"]:,.1f} across {summary["total_posts"]} posts.')
        if model_metrics.get('available'):
            insights.append(f'🤖 Personalized XGBoost model is active with R²={model_metrics["R2"]:.2f} on the test split.')
        else:
            insights.append(f'🤖 {model_metrics["reason"]}')
    else:
        insights.append('No real Instagram media is available in the current cache yet.')

    analytics_payload = {
        'generated_at': pd.Timestamp.utcnow().isoformat(),
        'metrics': summary,
        'model_metrics': model_metrics,
        'insights': insights,
        'best_days': best_days,
        'best_hours': best_hours,
        'analytics_timezone': getattr(__import__('django.conf', fromlist=['settings']).settings, 'INSTAGRAM_ANALYTICS_TIME_ZONE', 'Asia/Kolkata'),
        'chart_files': LIVE_CHART_FILES,
        'model_feature_files': MODEL_FEATURE_FILES,
        'best_time_files': BEST_TIME_FILES,
        'hashtag_caption_files': HASHTAG_CAPTION_FILES,
        'media_type_files': MEDIA_TYPE_FILES,
    }
    (output_dir / 'analytics.json').write_text(json.dumps(analytics_payload, indent=2), encoding='utf-8')
    return analytics_payload
