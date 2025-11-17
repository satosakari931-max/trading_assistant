def load_data(file_path):
    import pandas as pd
    data = pd.read_csv(file_path)
    return data

def preprocess_data(data):
    # Example preprocessing: fill missing values and convert date column to datetime
    data.fillna(method='ffill', inplace=True)
    data['date'] = pd.to_datetime(data['date'])
    return data