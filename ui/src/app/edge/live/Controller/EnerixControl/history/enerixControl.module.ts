import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";
import { EnerixControlChartComponent } from "./chart/chart";
import { FlatComponent } from "./flat/flat";
import { ControllerEnerixControlHistoryComponent } from "./new-navigation/new-navigation";
import { ControllerEnerixOverviewComponent as ControllerEnerixControlOverviewComponent } from "./overview/overview";

@NgModule({
    imports: [CommonModule, SharedModule, EnerixControlChartComponent, ControllerEnerixControlHistoryComponent],
    declarations: [FlatComponent, ControllerEnerixControlOverviewComponent],
    exports: [
        FlatComponent,
        ControllerEnerixControlOverviewComponent,
        EnerixControlChartComponent,
        ControllerEnerixControlHistoryComponent,
    ],
})
export class ControllerEnerixControlControlHistory {}
