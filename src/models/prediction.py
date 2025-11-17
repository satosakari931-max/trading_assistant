class PredictionModel:
    def __init__(self, model_type='linear_regression'):
        self.model_type = model_type
        self.model = None

    def train_model(self, X_train, y_train):
        if self.model_type == 'linear_regression':
            from sklearn.linear_model import LinearRegression
            self.model = LinearRegression()
        elif self.model_type == 'decision_tree':
            from sklearn.tree import DecisionTreeRegressor
            self.model = DecisionTreeRegressor()
        else:
            raise ValueError("Unsupported model type")

        self.model.fit(X_train, y_train)

    def predict(self, X_test):
        if self.model is None:
            raise Exception("Model has not been trained yet")
        return self.model.predict(X_test)